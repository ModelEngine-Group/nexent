# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Isolated contracts for hosted uploads, release settlement, and authorization."""

import gzip
import hashlib
import io
import json
import tarfile
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import zstandard
from contracts.errors.exceptions import RuntimeServiceUnavailableError
from contracts.hosted_agent import HostedHealthObservation, HostedHealthResult
from management.services.agent.hosted import archive, catalog, operations
from management.services.agent.hosted.inputs import DraftInput

from infrastructure.rdb import hosted_agent_access


def image(layers, *, platform="amd64", labels=None, rewrite_digest=False, extra=None):
    entries, names, diffs = {}, [], []
    for index, (encoded, decoded) in enumerate(layers):
        filename = f"blobs/sha256/{hashlib.sha256(encoded).hexdigest()}"
        entries[filename] = encoded
        names.append(filename)
        diffs.append("sha256:" + ("0" * 64 if rewrite_digest else hashlib.sha256(decoded).hexdigest()))
    config = json.dumps({"architecture": platform, "os": "linux", "rootfs": {"diff_ids": diffs},
                         "config": {"Labels": {"io.nexent.hosted.contract": "v1"} if labels is None else labels}}).encode()
    entries["config.json"] = config
    entries["manifest.json"] = json.dumps([{"Config": "config.json", "Layers": names}]).encode()
    if extra:
        entries[extra] = b""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as output:
        for name, body in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(body)
            output.addfile(info, io.BytesIO(body))
    data.seek(0)
    return data, "sha256:" + hashlib.sha256(config).hexdigest()


@pytest.mark.parametrize("encoder", [lambda b: b, gzip.compress, zstandard.ZstdCompressor().compress],
                         ids=["raw", "gzip", "zstd"])
def test_verify_uncompressed_layer_identity_at_limit(encoder):
    payload = b"layer bytes" * 2048
    stream, config_id = image([(encoder(payload), payload)])
    result = archive.inspect_docker_archive(stream, architecture="amd64", max_bytes=100_000, max_expanded_bytes=len(payload))
    assert result == {"image_id": config_id, "architecture": "amd64", "declared_contract_version": "v1"}


@pytest.mark.parametrize("kwargs,reason", [
    ({"platform": "arm64"}, "unsupported_image_platform"),
    ({"labels": {}}, "unsupported_image_contract"),
    ({"rewrite_digest": True}, "layer_digest_mismatch"),
    ({"extra": "../outside"}, "invalid_archive_entry"),
])
def test_invalid_archive_never_yields_deployable_identity(kwargs, reason):
    stream, _ = image([(b"data", b"data")], **kwargs)
    with pytest.raises(archive.ImageArchiveError, match=reason):
        archive.inspect_docker_archive(stream, architecture="amd64", max_bytes=10240, max_expanded_bytes=100)


def test_combined_expansion_limit_enforced_across_layers():
    parts = [b"first" * 10_000, b"second" * 10_000]
    stream, _ = image([(gzip.compress(value), value) for value in parts])
    with pytest.raises(archive.ImageArchiveError, match="expanded_image_too_large"):
        archive.inspect_docker_archive(stream, architecture="amd64", max_bytes=10240, max_expanded_bytes=sum(map(len, parts)) - 1)


def test_stable_private_archive_key_and_display_name():
    assert catalog.object_key("tenant-1", "a") != catalog.object_key("tenant-2", "a")
    assert catalog.object_key("../t", "a").startswith("hosted-agents/" + hashlib.sha256(b"../t").hexdigest())
    assert DraftInput(name=" Code Review ").name == "Code Review"


@pytest.mark.parametrize("groups,mode,permission", [([], False, "EDIT"), ([4], False, "PRIVATE"), ([4], True, "EDIT")])
def test_editor_requires_actual_tenant_group_membership(monkeypatch, groups, mode, permission):
    draft = SimpleNamespace(tenant_id="t", created_by="owner", ingroup_permission=permission, group_ids="4")
    monkeypatch.setattr(hosted_agent_access, "get_user_role_by_tenant", lambda *_: ("DEV",))
    monkeypatch.setattr(hosted_agent_access, "query_group_ids_by_user_in_tenant", lambda *_: groups)
    assert hosted_agent_access.hosted_accessible(draft, "other", "t", edit=True) is mode


def test_late_candidate_readiness_cannot_advance_version_and_is_reclaimed(monkeypatch):
    op = SimpleNamespace(attempt_id="a", operation_id="id", action="publish", status="running", error=None,
                         expected_version=1, expected_revision=2, version_no=2, agent_id=5, created_by="owner", tenant_id="t")
    session = Mock()
    session.scalar.return_value = op
    monkeypatch.setattr(operations, "get_db_session", lambda: nullcontext(session))
    draft = SimpleNamespace(current_version_no=1, hosted_binding={"draft_revision": 3})
    monkeypatch.setattr(operations, "draft_row", lambda *_a, **_kw: draft)
    operations._settle("id", "a", {"status": "succeeded"})
    assert (op.status, op.error, draft.current_version_no) == ("cleaning", "hosted_draft_changed", 1)
    operations._settle("id", "obsolete", {"status": "succeeded"})
    assert op.status == "cleaning"
    operations._settle("id", "a", {"status": "succeeded"})
    assert op.status == "conflict"
    session.execute.assert_not_called()


def test_failed_upload_retry_reacquires_tenant_quota(monkeypatch):
    image = SimpleNamespace(status="failed", writer_id=None, created_by="owner",
                            size_bytes=1024, expires_at=catalog.utc_now() + catalog.timedelta(hours=1))
    monkeypatch.setattr(catalog, "get_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(catalog, "draft_row", lambda *_: None)
    monkeypatch.setattr(catalog, "artifact_row", lambda *_, **__: image)
    reserve = Mock(side_effect=catalog.HostedError(429, "hosted_storage_quota"))
    monkeypatch.setattr(catalog, "reserve_quota", reserve)
    with pytest.raises(catalog.HostedError, match="hosted_storage_quota"):
        catalog.begin_upload(3, "owner", "t", "expired-reservation")
    assert reserve.call_count == 1
    assert (image.status, image.writer_id) == ("failed", None)


def test_expired_reservation_cannot_open_a_writer(monkeypatch):
    image = SimpleNamespace(status="reserved", writer_id=None, size_bytes=1, created_by="owner",
                            expires_at=catalog.utc_now() - catalog.timedelta(seconds=1))
    monkeypatch.setattr(catalog, "get_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(catalog, "draft_row", lambda *_: None)
    monkeypatch.setattr(catalog, "artifact_row", lambda *_a, **_kw: image)
    with pytest.raises(catalog.HostedError, match="hosted_upload_expired"):
        catalog.begin_upload(7, "owner", "t", "id")
    assert image.writer_id is None


@pytest.mark.asyncio
async def test_authorized_deployment_health_batches_preserve_versions_on_partial_outage(monkeypatch):
    ids = [f"{i:032x}" for i in range(101)]
    listing = {"items": [{"deployment_id": key, "status": "ready"} for key in ids], "operations": ["op"]}
    reader = AsyncMock(return_value=listing)
    monkeypatch.setattr(operations, "blocking", reader)
    observation = HostedHealthObservation(health="unavailable", checked_at="2026-12-11T09:00:00Z",
                                          verified_contract_version="v1", session_count=2)
    health = AsyncMock(side_effect=[HostedHealthResult(items={ids[0]: observation}),
                                    RuntimeServiceUnavailableError("offline")])
    monkeypatch.setattr(operations, "client", lambda: SimpleNamespace(hosted_health=health))
    result = await operations.deployments_with_health(7, "publisher", "tenant")
    reader.assert_awaited_once_with("list-deployments", operations.list_deployments, 7, "publisher", "tenant")
    for call, batch in zip(health.await_args_list, [ids[:100], ids[100:]], strict=True):
        query, user_id, tenant_id = call.args
        assert (query.agent_id, query.deployment_ids, user_id, tenant_id) == (7, batch, "publisher", "tenant")
    assert result["operations"] == ["op"]
    assert result["items"][0] == {"deployment_id": ids[0], "status": "ready", **observation.model_dump()}
    for item in result["items"][1:]:
        assert (item["status"], item["health"], item["checked_at"], item["session_count"]) == ("ready", "unknown", None, None)


@pytest.mark.asyncio
async def test_deployment_health_does_not_query_runtime_when_access_is_denied(monkeypatch):
    reader = AsyncMock(side_effect=catalog.HostedError(404, "hosted_draft_not_found"))
    monkeypatch.setattr(operations, "blocking", reader)
    client = Mock()
    monkeypatch.setattr(operations, "client", client)
    with pytest.raises(catalog.HostedError, match="hosted_draft_not_found"):
        await operations.deployments_with_health(7, "stranger", "other-tenant")
    client.assert_not_called()


@pytest.mark.parametrize("state,live,expected", [
    ("ready", False, "hosted_deployment_must_stop"),
    ("stopped", True, "hosted_version_in_use"),
    ("stopped", False, None),
])
def test_deletion_queues_only_stopped_unreferenced_deployment(monkeypatch, state, live, expected):
    from contracts.errors.exceptions import AgentRelationConflict
    from management.services.agent.hosted import retention

    session = Mock()
    session.scalar.return_value = session.get.return_value = None
    monkeypatch.setattr(retention, "capable", lambda *_: True)
    monkeypatch.setattr(retention, "hosted_accessible", lambda *_, **__: True)
    monkeypatch.setattr(retention, "live_deployment_reference", lambda *_: live)
    monkeypatch.setattr(retention, "active_deployment_tasks", lambda *_: False)
    deployment_id = "a" * 32
    snapshot = SimpleNamespace(version_no=2, hosted_binding={"status": state, "deployment": {"deployment_id": deployment_id}})
    draft = SimpleNamespace(tenant_id="tenant", agent_id=7)
    if expected:
        with pytest.raises(AgentRelationConflict, match=expected):
            retention.guard_deletion(session, draft, [snapshot], "publisher")
        session.add.assert_not_called()
    else:
        retention.guard_deletion(session, draft, [snapshot], "publisher")
        receipt = session.add.call_args.args[0]
        assert (receipt.action, receipt.tenant_id, receipt.version_no) == ("purge", "tenant", 2)
        assert receipt.retry_at > catalog.utc_now()
        assert receipt.operation_config["deployment"]["deployment_id"] == deployment_id


@pytest.mark.parametrize("sealed,deleted", [(True, True), (True, False), (False, True)])
def test_archive_cleanup_only_enqueues_verified_removed_content(monkeypatch, sealed, deleted):
    from management.services.agent.hosted import retention

    image = SimpleNamespace(status="ready" if sealed else "reserved", artifact_id="a"*32, image_id="sha256:" + "b"*64,
                            tenant_id="tenant", agent_id=5, archive_sha256="c"*64, delete_flag="N", updated_by="owner")
    session = Mock()
    session.scalar.return_value = image
    monkeypatch.setattr(retention, "get_db_session", lambda: nullcontext(session))
    deletion = Mock(return_value=(deleted, ""))
    monkeypatch.setattr(retention, "hosted_image_store", lambda: SimpleNamespace(delete_file=deletion))
    lock = Mock()
    monkeypatch.setattr(retention, "lock_hosted_image_digest", lock)
    retention.collect_unused_image()
    assert image.delete_flag == ("Y" if deleted else "N")
    assert lock.called is sealed
    if not (sealed and deleted):
        session.add.assert_not_called()
        return
    operation = session.add.call_args.args[0]
    assert (operation.action, operation.status, operation.created_by) == ("reclaim_image", "pending", "hosted-retention")
    assert operation.operation_config["deployment"]["image_id"] == image.image_id
    assert deletion.call_args.args == (operation.operation_config["deployment"]["object_key"],)
