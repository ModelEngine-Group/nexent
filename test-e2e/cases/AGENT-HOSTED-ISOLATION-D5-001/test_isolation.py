# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise hosted tenant volumes, remote termination and Docker compatibility."""

import asyncio
import hashlib
import json
import secrets
import subprocess
import tarfile
import tempfile
import time
from contextlib import asynccontextmanager, closing, contextmanager
from types import SimpleNamespace
from uuid import uuid4

import docker
import httpx
import pytest
from contracts.constants import environment
from contracts.hosted_agent import HostedDeploymentCommand, HostedDeploymentSpec
from management.services.agent.hosted import catalog, operations
from management.services.agent.hosted.inputs import ActionInput, ConfigInput
from runtime.hosted import worker
from runtime.hosted.protocol import HostedClient, follow_task
from shared.config import test_root as local_home
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.object_storage import hosted_images
from infrastructure.rdb import client as database
from infrastructure.rdb import hosted_agent_access
from infrastructure.rdb import hosted_runtime as receipts
from infrastructure.rdb.account_record import RolePermission
from infrastructure.rdb.agent_execution import AgentExecution
from infrastructure.rdb.agent_record import AgentInfo, AgentVersion
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.rdb.hosted_health import HostedDeploymentHealth, deployment_health, observed

pytestmark = [pytest.mark.case_id("AGENT-HOSTED-ISOLATION-D5-001"), pytest.mark.stage("D5")]


@pytest.fixture(scope="module")
def pg():
    name = "nx-hosted-d5-db-" + uuid4().hex
    password = secrets.token_hex(24)
    with closing(docker.from_env()) as client:
        db = client.containers.run("postgres:15-alpine", name=name, detach=True,
                                   ports={"5432/tcp": ("127.0.0.1", None)}, environment={"POSTGRES_PASSWORD": password})
        engine = None
        try:
            db.reload()
            port = db.attrs["NetworkSettings"]["Ports"]["5432/tcp"][0]["HostPort"]
            engine = create_engine(f"postgresql://postgres:{password}@127.0.0.1:{port}/postgres")
            for _ in range(120):
                try:
                    with engine.begin() as cn:
                        cn.execute(text("CREATE SCHEMA nexent"))
                    break
                except OperationalError:
                    time.sleep(0.2)
            else:
                pytest.fail("Case-owned PostgreSQL failed to start")
            for model in (AgentInfo, AgentVersion, RolePermission, hosted_agent_access.HostedImage, hosted_agent_access.HostedOperation,
                          receipts.HostedSession, receipts.HostedRuntimeOperation, HostedDeploymentHealth, ConversationRecord, AgentExecution):
                model.__table__.create(engine)
            with engine.begin() as connection:
                connection.execute(RolePermission.__table__.insert().values(user_role="DEV", permission_category="RESOURCE",
                               permission_type="AGENT", permission_subtype="CREATE"))
            yield engine
        finally:
            if engine:
                engine.dispose()
            db.remove(force=True, v=True)


@contextmanager
def node(monkeypatch, pg, *, minimum=False):
    source = local_home() / "assets/d4/hosted-agents/v1.tar"
    assert source.is_file(), "Required v1 fixture image archive is unavailable"
    tenant = "hosted-d5-" + uuid4().hex
    actor = ServicePrincipal("owner", tenant)
    proxy = None
    if minimum:
        description = local_home() / "assets/d5/hosted-agents/docker-18.09.json"
        assert description.is_file(), "A dedicated Docker Engine 18.09 / API 1.39 worker is required"
        inventory = json.loads(description.read_bytes())
        proxy = inventory.pop("test_http_proxy", None)
        config = worker.WorkerConfig.model_validate(inventory)
    else:
        endpoint = subprocess.check_output(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], text=True).strip()
        config = worker.WorkerConfig(docker_host=endpoint, network="temporary")
    prefix = "hosted-d5-" + uuid4().hex[:16]
    config = config.model_copy(update={"network": prefix})
    monkeypatch.setattr(database.db_client, "session_maker", sessionmaker(bind=pg))
    monkeypatch.setattr(worker, "config_for", lambda tenant_id: config if tenant_id == tenant else None)
    monkeypatch.setattr(environment, "HOSTED_INSTANCE_SIGNING_KEY", secrets.token_hex(32))
    monkeypatch.setattr(environment, "HOSTED_AGENTS_ENABLED", True)
    monkeypatch.setattr(environment, "HOSTED_AGENT_PUBLISHER_TENANTS", {tenant})
    # The actor's already-authenticated tenant roles and sealed archive storage are the external boundaries.
    monkeypatch.setattr(catalog, "get_user_role_by_tenant", lambda *_: ("DEV",))
    monkeypatch.setattr(hosted_agent_access, "get_user_role_by_tenant", lambda *_: ("DEV",))
    artifact = uuid4().hex
    key = catalog.object_key(tenant, artifact)
    with source.open("rb") as fh:
        sha = hashlib.file_digest(fh, "sha256").hexdigest()
    with tarfile.open(source, mode="r:") as archive:
        record = json.load(archive.extractfile("manifest.json"))[0]
        image_id = "sha256:" + hashlib.file_digest(archive.extractfile(record["Config"]), "sha256").hexdigest()
    def receive(object_key):
        assert object_key == key
        return True, source.open("rb")
    monkeypatch.setattr(hosted_images, "hosted_image_store", lambda: SimpleNamespace(get_file_stream=receive))

    with worker._client(config) as client:
        version = client.version()
        if minimum:
            assert version["Version"].startswith("18.09.") and version["ApiVersion"] == "1.39", version["Version"]
        try:
            client.images.get("nexent-hosted/by-config:" + image_id.removeprefix("sha256:"))
            image_existed = True
        except docker.errors.ImageNotFound:
            image_existed = False
        bridge = client.networks.create(prefix, driver="bridge", options={"com.docker.network.bridge.enable_icc": "false"})
        spec = HostedDeploymentSpec(deployment_id=uuid4().hex, agent_id=9, version_no=1, artifact_id=artifact,
                                    object_key=key, image_id=image_id, archive_sha256=sha,
                                    resource_profile="medium" if minimum else "small")
        try:
            receipts.accept_operation(HostedDeploymentCommand(operation_id=uuid4().hex, action="prepare", deployment=spec), actor)
            yield SimpleNamespace(actor=actor, spec=spec, client=client, config=config, archive=source, pg=pg, proxy=proxy)
        finally:
            labels = {"label": worker._PREFIX + "tenant=" + worker._identity(tenant)}
            for container in client.containers.list(all=True, filters=labels):
                container.remove(force=True)
            for volume in client.volumes.list(filters=labels):
                volume.remove()
            assert not client.containers.list(all=True, filters=labels) and not client.volumes.list(filters=labels)
            bridge.remove()
            if not image_existed:
                try:
                    client.images.remove("nexent-hosted/by-config:" + image_id.removeprefix("sha256:"))
                except docker.errors.ImageNotFound:
                    pass


@asynccontextmanager
async def ready(instance, *, proxy=None, diagnose=None):
    transport = httpx.AsyncHTTPTransport(proxy=proxy) if proxy else None
    recoverable_errors = (httpx.TransportError, httpx.HTTPStatusError, TimeoutError)
    if proxy:
        from socksio.exceptions import ProtocolError

        recoverable_errors += (ProtocolError,)
    async with HostedClient(instance, transport=transport) as client:
        for _ in range(240 if proxy else 100):
            try:
                await client.ready()
                break
            except recoverable_errors:
                await asyncio.sleep(0.25)
        else:
            details = diagnose() if diagnose is not None else ""
            pytest.fail("Hosted instance never became ready. " + details)
        yield client


async def prompt(client, context, text):
    task = await client.submit(context, uuid4().hex, text)
    events = []
    async def emit(event):
        events.append(event)
    async def running():
        return False
    result = await follow_task(client, task, emit, running, timeout=90)
    return result, events


@pytest.mark.asyncio
async def test_hosted_user_isolation_cancel_and_restart(monkeypatch, pg):
    with node(monkeypatch, pg) as env:
        alice, bob = env.actor, ServicePrincipal("peer", env.actor.tenant_id)
        addresses = [worker.ensure_instance(env.spec, user) for user in (alice, bob)]
        containers = [env.client.containers.get("nxh-" + worker._identity(user.tenant_id, user.user_id,
                      env.spec.deployment_id, "user")[:40]) for user in (alice, bob)]
        assert {mount["Name"] for mount in containers[0].attrs["Mounts"]}.isdisjoint(
            {mount["Name"] for mount in containers[1].attrs["Mounts"]})
        for index, container in enumerate(containers):
            assert container.exec_run(["sh", "-c", f"echo HOSTED_D4_V{index + 1} > /workspace/release.txt"]).exit_code == 0
        context_a, context_b = uuid4().hex, uuid4().hex
        async with ready(addresses[0]) as a, ready(addresses[1]) as b:
            result_a, result_b = await asyncio.gather(prompt(a, context_a, "read release.txt"), prompt(b, context_b, "read release.txt"))
            for index, (status, events) in enumerate((result_a, result_b)):
                answers = " ".join(ev.text for ev in events if ev.kind == "answer")
                assert status == "completed" and f"HOSTED_D4_V{index + 1}" in answers
                assert f"HOSTED_D4_V{2 - index}" not in answers
            async with HostedClient(type(addresses[0])(addresses[1].url, addresses[0].token)) as foreign:
                with pytest.raises(httpx.HTTPStatusError) as rejected:
                    await foreign.lookup(context_b, uuid4().hex)
                assert rejected.value.response.status_code == 401
            marker = "remember-marker keep-" + uuid4().hex[:10]
            assert (await prompt(a, context_a, marker))[0] == "completed"
            async def noop(event):
                pass
            async def yes():
                return True
            async def no():
                return False
            a_task, b_task = await asyncio.gather(a.submit(context_a, uuid4().hex, "wait-for-stop"),
                                                   b.submit(context_b, uuid4().hex, "wait-for-stop"))
            assert await asyncio.gather(follow_task(a, a_task, noop, yes), follow_task(b, b_task, noop, no)) == ["stopped", "completed"]
        containers[0].restart(timeout=10)
        async with ready(worker.ensure_instance(env.spec, alice)) as resumed:
            state, events = await prompt(resumed, context_a, "previous-marker")
            assert state == "completed" and any(marker.split()[1] in (ev.text or "") for ev in events)
            state, events = await prompt(resumed, context_a, "read release.txt")
            assert state == "completed" and any("HOSTED_D4_V1" in (ev.text or "") for ev in events)


@pytest.mark.asyncio
async def test_hosted_stale_candidate_does_not_replace_healthy_release(monkeypatch, pg):
    with node(monkeypatch, pg) as env:
        actor, base = env.actor, env.spec
        draft = catalog.create_draft(actor.user_id, actor.tenant_id, "stale candidate", "")
        aid = draft["agent_id"]
        with database.get_db_session() as db:
            from datetime import datetime
            db.add(hosted_agent_access.HostedImage(artifact_id=base.artifact_id, agent_id=aid,
                   tenant_id=actor.tenant_id, filename="agent.tar", size_bytes=env.archive.stat().st_size, status="ready",
                   image_id=base.image_id, archive_sha256=base.archive_sha256, expires_at=datetime.now(),
                   created_by=actor.user_id, updated_by=actor.user_id))
        config = catalog.save_config(aid, actor.user_id, actor.tenant_id, ConfigInput(draft_revision=1, artifact_id=base.artifact_id))

        async def candidate(revision, invalidate):
            operations.submit(aid, actor.user_id, actor.tenant_id, ActionInput(action="publish", draft_revision=revision), uuid4().hex)
            op, attempt, _, _, command = operations._claim()
            receipts.accept_operation(command, actor)
            claimed = next(item for item in receipts.claim_operations(16) if item[0]["operation_id"] == op)
            instance = worker.ensure_instance(command.deployment, actor, purpose="probe")
            async with ready(instance) as probe:
                assert await probe.lookup(uuid4().hex, uuid4().hex) is None
            receipts.touch_operation(op, claimed[3], status="succeeded")
            summary = deployment_health(actor.tenant_id, aid, [command.deployment.deployment_id])
            assert summary[op]["verified_contract_version"] == "v1" and summary[op]["health"] == "ready"
            assert summary[op]["checked_at"] and summary[op]["session_count"] == 0
            assert deployment_health("unrelated-tenant", aid, [op]) == {}
            # A stale observer cannot mark a newer deployment unavailable.
            observed(op, uuid4().hex, "unavailable")
            assert deployment_health(actor.tenant_id, aid, [op])[op]["health"] == "ready"
            if invalidate:
                catalog.save_config(aid, actor.user_id, actor.tenant_id, ConfigInput(draft_revision=revision, artifact_id=base.artifact_id))
            operations._settle(op, attempt, {"status": "succeeded"})
            return command.deployment

        old = await candidate(config["draft_revision"], False)
        current = catalog.get_config(aid, actor.user_id, actor.tenant_id)
        stale = await candidate(current["draft_revision"], True)
        published = hosted_agent_access.resolve_hosted_binding(aid, 0, actor.user_id, actor.tenant_id)
        assert published["deployment_id"] == old.deployment_id and published["version_no"] == 1
        with database.get_db_session() as db:
            assert db.scalar(select(hosted_agent_access.HostedOperation.status).where(
                hosted_agent_access.HostedOperation.operation_id == stale.deployment_id)) == "cleaning"
        async with ready(worker.ensure_instance(old, actor)) as active:
            state, events = await prompt(active, uuid4().hex, "read release.txt")
            assert state == "completed" and any("HOSTED_D4_V1" in (ev.text or "") for ev in events)
        worker.release_instances(stale.deployment_id, actor, discard_volumes=True)
        stale_filter = {"label": worker._PREFIX + "deployment=" + stale.deployment_id}
        assert not env.client.volumes.list(filters=stale_filter)
        active_filter = {"label": worker._PREFIX + "deployment=" + old.deployment_id}
        assert env.client.volumes.list(filters=active_filter)
        async with ready(worker.ensure_instance(old, actor)) as retained:
            assert (await prompt(retained, uuid4().hex, "read release.txt"))[0] == "completed"


@pytest.mark.asyncio
async def test_hosted_minimum_engine_import_and_invoke(monkeypatch, pg):
    with node(monkeypatch, pg, minimum=True) as env:
        # Force import through the production sanitizer even when the fixture's immutable ID is cached.
        with env.archive.open("rb") as original, tempfile.TemporaryFile() as normalized:
            worker._sanitize_archive(original, normalized, env.spec)
            for frame in env.client.api.load_image(normalized):
                assert "error" not in frame
        endpoint = worker.ensure_instance(env.spec, env.actor)
        def diagnostics():
            containers = env.client.containers.list(all=True, filters={"label": worker._PREFIX + "deployment=" + env.spec.deployment_id})
            return "; ".join(f"status={c.status} restarts={c.attrs.get('RestartCount')} "
                             f"output={c.logs(tail=8).decode(errors='replace')[:512]}" for c in containers)

        async with ready(endpoint, proxy=env.proxy, diagnose=diagnostics) as client:
            state, events = await prompt(client, uuid4().hex, "read release.txt")
            assert state == "completed" and any("HOSTED_D4_V1" in (ev.text or "") for ev in events)
        worker.release_instances(env.spec.deployment_id, env.actor, discard_volumes=True)
        labels = {"label": worker._PREFIX + "deployment=" + env.spec.deployment_id}
        assert not env.client.containers.list(all=True, filters=labels) and not env.client.volumes.list(filters=labels)
