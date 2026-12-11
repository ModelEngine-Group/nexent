# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Hosted chat, transport recovery and archival compatibility contracts."""

import gzip
import hashlib
import io
import json
import tarfile
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from contracts.agent import AgentRequest
from contracts.agentos import (
    AgentRunReference,
    CompatibilityConversationRun,
    PreparedHostedAgentRun,
)
from contracts.constants import environment
from contracts.errors.exceptions import ForbiddenError, ValidationError
from contracts.hosted_agent import HostedDeploymentCommand, HostedDeploymentSpec
from runtime.agentos import conversation_preparation as preparation
from runtime.hosted import service, worker
from runtime.hosted.protocol import (
    EventPage,
    HostedClient,
    HostedEvent,
    HostedProtocolError,
    HostedUnconfirmed,
    Instance,
    follow_task,
)

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.agent_execution import RunIdentity

ACTOR = ServicePrincipal("user", "tenant")
REF = AgentRunReference(conversation_id=1, run_id="a" * 32)


def deployment(**updates):
    artifact = "e" * 32
    values = {
        "deployment_id": "d" * 32, "artifact_id": artifact, "agent_id": 12, "version_no": 3,
        "object_key": f"hosted-agents/{hashlib.sha256(b'tenant').hexdigest()}/{artifact}.tar",
        "image_id": "sha256:" + "0" * 64, "archive_sha256": "1" * 64,
    }
    return HostedDeploymentSpec(**{**values, **updates})


def test_hosted_compilation_pins_version_and_rejects_unsupported_inputs(monkeypatch):
    monkeypatch.setattr(environment, "HOSTED_AGENTS_ENABLED", True)
    spec = deployment()
    lookup = Mock(return_value=spec.model_dump())
    monkeypatch.setattr(preparation, "resolve_hosted_binding", lookup)
    monkeypatch.setattr(preparation, "read_pin", lambda *args: (12, 3, spec.deployment_id))
    request = AgentRequest(agent_id=12, version_no=5, query="question", conversation_id=1)
    payload = CompatibilityConversationRun(request=request.model_dump())

    def compile_turn(**kwargs):
        return preparation._compile_turn(payload, request.model_copy(update=kwargs), REF, ACTOR,
                                         conversation={"agent_id": 12}, boundary=2, confirmation=None)

    snapshot = compile_turn().snapshot
    assert isinstance(snapshot, PreparedHostedAgentRun) and snapshot.deployment.version_no == 3
    assert snapshot.input.query == "question" and "models" not in snapshot.model_dump()
    lookup.assert_called_once_with(12, 3, "user", "tenant")
    with pytest.raises(ValidationError):
        compile_turn(enable_plan=True)
    with pytest.raises(ForbiddenError):
        compile_turn(agent_id=11)


def test_operation_rejects_foreign_artifact_and_empty_prompt():
    spec = deployment()
    spec.verify_artifact_owner("tenant")
    with pytest.raises(PermissionError):
        spec.verify_artifact_owner("other")
    with pytest.raises(ValueError):
        HostedDeploymentCommand(operation_id="a" * 32, action="test", deployment=spec)
    assert HostedDeploymentCommand(operation_id="a" * 32, action="test", deployment=spec, prompt="test").prompt == "test"


@pytest.mark.asyncio
async def test_lost_acceptance_is_reconciled_without_duplicate_prompt():
    calls = []

    def rpc(request):
        assert request.headers["Authorization"] == "Bearer private"
        msg = json.loads(request.content)
        calls.append(msg["method"])
        if msg["method"] == "SendStreamingMessage":
            assert msg["params"]["message"]["messageId"] == "message"
            raise httpx.ReadTimeout("reply lost")
        receipt = {"state": "missing"} if len(calls) == 1 else {"state": "accepted", "taskId": "remote"}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": receipt})

    async with HostedClient(Instance("http://worker", "private"), transport=httpx.MockTransport(rpc)) as client:
        assert await client.submit("ctx", "message", "hello") == "remote"
    assert calls == ["nexent.hosted.resolveSubmission", "SendStreamingMessage", "nexent.hosted.resolveSubmission"]


@pytest.mark.asyncio
async def test_missing_acknowledgement_does_not_resend_an_uncertain_task():
    client = HostedClient(Instance("http://worker", "secret"))
    client.lookup = AsyncMock(return_value=None)
    client._rpc = AsyncMock(side_effect=httpx.ReadError("lost"))
    async with client:
        with pytest.raises(HostedUnconfirmed):
            await client.submit("c", "m", "question")
    assert client._rpc.await_count == 1


@pytest.mark.asyncio
async def test_consumption_checks_sequence_and_confirms_stop():
    client = HostedClient(Instance("http://worker", "secret"))
    client._rpc = AsyncMock(return_value={"events": [{"seq": 2, "kind": "answer", "text": "missing"}],
                                          "nextSeq": 2, "terminal": False})
    async with client:
        with pytest.raises(HostedProtocolError, match="sequence"):
            await client.page("t", 0)
    driver = AsyncMock()
    driver.page.side_effect = [
        EventPage([HostedEvent(seq=1, kind="tool", name="read", status="running")], False),
        EventPage([HostedEvent(seq=2, kind="terminal", status="stopped")], True),
    ]
    emitted = AsyncMock()
    assert await follow_task(driver, "task", emitted, AsyncMock(side_effect=[False, True])) == "stopped"
    driver.cancel.assert_awaited_once_with("task")
    assert emitted.await_count == 1 and emitted.await_args.args[0].name == "read"


@pytest.mark.asyncio
async def test_main_chat_settles_only_confirmed_remote_tasks(monkeypatch):
    spec = deployment()
    payload = PreparedHostedAgentRun(mode="hosted", input={"query": "hello"}, deployment=spec, **REF.model_dump())
    identity = RunIdentity("tenant", "user", REF.conversation_id, REF.run_id)
    data = {
        "authorize-release": spec.model_dump(), "mark-running": True, "stop-requested": False,
        "pin": ("ctx", None, None),
    }
    actions = []

    async def fake_io(name, function, *args, **kwargs):
        actions.append((name, args))
        return data.get(name)

    client = AsyncMock()
    client.submit.return_value = "remote"
    client.page.return_value = EventPage([HostedEvent(seq=1, kind="answer", text="reply"),
                                        HostedEvent(seq=2, kind="terminal", status="completed")], True)

    @asynccontextmanager
    async def ready(*args, **kwargs):
        yield client

    monkeypatch.setattr(service, "io", fake_io)
    monkeypatch.setattr(service, "ready_instance", ready)
    projected = AsyncMock()
    assert await service.hosted_conversation(payload, ACTOR, identity, projected) == "completed"
    projected.assert_awaited_once_with({"type": "final_answer", "content": "reply"})
    assert actions[-1][0] == "settle-message"
    client.submit.assert_awaited_once_with("ctx", REF.run_id, "hello")
    data["pin"] = ("ctx", "old", None)
    client.lookup.return_value = None
    with pytest.raises(HostedUnconfirmed):
        await service.hosted_conversation(payload, ACTOR, identity, projected)
    assert client.submit.await_count == 1


def test_repack_compressed_image_for_legacy_daemon_without_tags():
    content = b"layer bytes"
    config = json.dumps({"rootfs": {"diff_ids": ["sha256:" + hashlib.sha256(content).hexdigest()]}}).encode()
    config_hash = hashlib.sha256(config).hexdigest()
    manifest = [{"Config": "blobs/c", "Layers": ["blobs/l"], "RepoTags": ["important:stable"]}]
    source, result = io.BytesIO(), io.BytesIO()
    with tarfile.open(fileobj=source, mode="w") as archive:
        for name, data in [("manifest.json", json.dumps(manifest).encode()), ("blobs/c", config),
                           ("blobs/l", gzip.compress(content)), ("repositories", b"untrusted")]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    worker._sanitize_archive(source, result, deployment(image_id="sha256:" + config_hash))
    with tarfile.open(fileobj=result) as archive:
        assert archive.getnames() == [config_hash + ".json", "layer-0/layer.tar", "manifest.json"]
        assert archive.extractfile("layer-0/layer.tar").read() == content
        assert json.load(archive.extractfile("manifest.json"))[0]["RepoTags"] == ["nexent-hosted/by-config:" + config_hash]


@pytest.mark.parametrize("api,ok", [("1.39", True), ("1.52", True), ("1.38", False)])
def test_worker_negotiates_daemon_version_and_rejects_old_daemons(monkeypatch, api, ok):
    factory = Mock()
    factory.return_value.version.return_value = {"ApiVersion": api}
    monkeypatch.setattr(worker.docker, "DockerClient", factory)
    config = worker.WorkerConfig(docker_host="unix:///dedicated.sock", network="isolated")
    if ok:
        with worker._client(config):
            pass
    else:
        with pytest.raises(worker.WorkerUnavailable), worker._client(config):
            pytest.fail("old daemon admitted")
    assert factory.call_args.kwargs["version"] == "auto"
    factory.return_value.close.assert_called_once()


@pytest.mark.asyncio
async def test_explicit_end_of_stream_at_saved_cursor():
    async with HostedClient(Instance("http://worker", "secret")) as client:
        client._rpc = AsyncMock(return_value={"events": [], "nextSeq": 7, "terminal": True})
        assert await client.page("task", 7) == EventPage([], True)
        with pytest.raises(HostedProtocolError):
            await client.page("task", 0)


@pytest.mark.parametrize("binding,version,supported", [("JSONRPC", "1.0", True), ("HTTP+JSON", "1.0", False), ("JSONRPC", "0.3", False)])
@pytest.mark.asyncio
async def test_card_protocol_is_checked_without_following_its_url(binding, version, supported):
    def respond(request):
        assert request.url.host == "worker"
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"ready": True})
        return httpx.Response(200, json={"supportedInterfaces": [{"url": "https://unrelated.invalid", "protocolBinding": binding,
                             "protocolVersion": version}], "capabilities": {"streaming": True,
                             "extensions": [{"uri": "urn:nexent:hosted:v1"}]}})
    async with HostedClient(Instance("http://worker", "secret"), transport=httpx.MockTransport(respond)) as client:
        if supported:
            await client.ready()
        else:
            with pytest.raises(HostedProtocolError, match="JSON-RPC"):
                await client.ready()


@pytest.mark.asyncio
async def test_expired_process_owner_never_reexecutes_an_unconfirmed_prompt(monkeypatch):
    rows = [("tenant", "user", 1, "dep", "ctx", "old-message", "task")]
    writes = []

    async def run_op(name, function, *args, **kwargs):
        if name == "unconfirmed":
            return rows
        if name == "locate-unconfirmed":
            return Instance("http://worker", "secret")
        assert name == "release-unconfirmed"
        writes.append(args)

    remote = AsyncMock()
    remote.terminal_status.side_effect = [None, "stopped"]

    @asynccontextmanager
    async def remote_client(_instance):
        yield remote

    monkeypatch.setattr(service, "io", run_op)
    monkeypatch.setattr(service, "HostedClient", remote_client)
    await service.reconcile_unconfirmed()
    remote.cancel.assert_awaited_once_with("task")
    assert not writes
    await service.reconcile_unconfirmed()
    assert writes == [(1, ACTOR, "old-message", None, None)]
    remote.submit.assert_not_awaited()


@pytest.mark.asyncio
async def test_purge_refuses_to_remove_volumes_for_retained_conversations(monkeypatch):
    request = HostedDeploymentCommand(operation_id="a" * 32, action="purge", deployment=deployment())
    run_op = AsyncMock(return_value=True)
    monkeypatch.setattr(service, "io", run_op)
    with pytest.raises(ValueError, match="retained"):
        await service._execute(request, ACTOR, "lease")
    assert run_op.await_count == 1 and run_op.await_args.args[0] == "retained-sessions"


@pytest.mark.parametrize("enabled", [False, True])
def test_pinned_conversation_cannot_switch_to_native_after_feature_rollback(monkeypatch, enabled):
    monkeypatch.setattr(environment, "HOSTED_AGENTS_ENABLED", enabled)
    monkeypatch.setattr(preparation, "read_pin", lambda *args: (12, 3, "deployment"))
    request = AgentRequest(agent_id=42, query="follow-up", conversation_id=1)
    with pytest.raises(ForbiddenError):
        preparation._compile_turn(CompatibilityConversationRun(request=request.model_dump()), request, REF, ACTOR,
                                  conversation={"agent_id": 12}, boundary=1, confirmation=None)


def test_failed_health_probes_backoff_then_require_explicit_restart():
    from infrastructure.rdb.hosted_health import HostedDeploymentHealth, _record

    row = HostedDeploymentHealth(failures=0)
    _record(row, "ready", schedule=True)
    assert row.contract == "v1" and row.next_check_at > row.checked_at
    for attempt in range(1, 4):
        _record(row, "unavailable", schedule=True)
        assert row.failures == attempt
        if attempt < 3:
            assert (row.next_check_at - row.checked_at).total_seconds() == 60 * 2 ** attempt
    assert row.next_check_at is None and row.state == "unavailable"


@pytest.mark.asyncio
async def test_expired_events_are_explicit_protocol_failures():
    from runtime.hosted.protocol import HostedEventsExpired

    def expired(request):
        message = json.loads(request.content)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": message["id"],
                                         "error": {"code": -32010, "message": "history pruned"}})

    async with HostedClient(Instance("http://worker", "secret"), transport=httpx.MockTransport(expired)) as client:
        with pytest.raises(HostedEventsExpired):
            await client.page("task", 7)


def test_model_broker_grant_is_scoped_and_outlasts_one_bounded_turn(monkeypatch):
    monkeypatch.setattr(worker.time, "time", lambda: 100000)
    grant = {"token": "scoped-grant", "model": "bound-model", "expires_at": 104000,
             "base_url": "https://proxy.example/v1"}
    model_env, expiry = worker._validate_grant(grant)
    assert model_env == {"DEEPSEEK_API_KEY": "scoped-grant", "DEEPSEEK_BASE_URL": grant["base_url"],
                         "NEXENT_HOSTED_MODEL": grant["model"]}
    assert expiry == grant["expires_at"]
    for replacement in ({"token": ""}, {"model": "x\ny"}, {"base_url": "https:///v1"},
                        {"base_url": "http://proxy/v1"}, {"expires_at": 101000}, {"expires_at": 200000}):
        with pytest.raises(worker.WorkerUnavailable):
            worker._validate_grant({**grant, **replacement})


@pytest.mark.parametrize("consumer,owned,deleted", [(True, True, False), (False, False, False), (False, True, True)])
def test_cache_gc_uses_only_the_reserved_tag_and_preserves_stopped_consumers(monkeypatch, consumer, owned, deleted):
    from contextlib import contextmanager

    spec = deployment()
    client = Mock()
    cache = worker.cache_tag(spec)
    client.images.get.return_value.tags = [cache, "external/keep:existing"]
    client.containers.list.return_value = ["stopped"] if consumer else []
    db = Mock()
    db.scalars.return_value.all.return_value = []

    @contextmanager
    def configured(_config):
        yield client

    @contextmanager
    def connection():
        yield db

    monkeypatch.setattr(worker, "get_db_session", connection)
    monkeypatch.setattr(worker, "_client", configured)
    monkeypatch.setattr(worker, "cache_owner_marker", lambda *_args: Mock())
    monkeypatch.setattr(worker, "config_for", lambda _tenant: object())
    monkeypatch.setattr(worker, "_verified_config", lambda *_args: owned)
    if deleted:
        worker.reclaim_image_tag(spec, ACTOR)
        client.images.remove.assert_called_once_with(cache, force=False, noprune=True)
    else:
        with pytest.raises((worker.ImageInUse, worker.WorkerUnavailable)):
            worker.reclaim_image_tag(spec, ACTOR)
        client.images.remove.assert_not_called()
    client.images.prune.assert_not_called()
