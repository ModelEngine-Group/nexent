# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Regression tests for Daily resource isolation and deferred cleanup."""

from contextlib import asynccontextmanager
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "automation"))
from shared import asset_cleanup, resource_ids


def test_absence_check_excludes_private_fixture_schemas_and_retries_collisions(monkeypatch):
    sql = Mock(side_effect=[RuntimeError("candidate identifier is occupied"), None])
    monkeypatch.setattr(resource_ids, "postgres_sql", sql)
    monkeypatch.setattr(resource_ids, "_ALLOCATED", {})
    selected = resource_ids.absent_numeric_id("case")
    assert selected == resource_ids._candidate("case", 1)
    assert sql.call_count == 2
    for call in sql.call_args_list:
        assert "table_schema = 'nexent'" in call.args[0]
        assert "column_name = 'id'" in call.args[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("section", ["owned_indices", "owned_knowledge", "owned_knowledge_bases", "knowledge"])
@pytest.mark.parametrize("state,expected", [
    ("success", "DELETED"), ("blocked", "ORPHANED"), ("pending", "ORPHANED"),
    ("foreign_target", "ORPHANED"), ("missing_id", "ORPHANED"), ("unauthorized", "ORPHANED"), ("unknown", "ORPHANED"),
])
async def test_deferred_index_cleanup_requires_owner_receipt(monkeypatch, section, state, expected):
    key = "alias" if section == "knowledge" else "owned"
    item = {"source": "dynamic", "value": "owned", "owner_case_id": "mine",
            "cleanup": {"service": "config", "method": "DELETE", "path": "/indices/owned"}}
    if state == "foreign_target":
        item["cleanup"]["path"] = "/indices/other"
    monkeypatch.setattr(asset_cleanup, "all_registered_assets", lambda: {section: {key: item}})
    monkeypatch.setattr(asset_cleanup, "sign_in", AsyncMock(return_value=SimpleNamespace(access_token="fixture")))
    mark = Mock()
    monkeypatch.setattr(asset_cleanup, "mark_asset_state", mark)
    monkeypatch.setattr(asset_cleanup.asyncio, "sleep", AsyncMock())
    checks = []

    async def lookup(path, *, params):
        assert path == "/indices/owned/deletion" and params == {"knowledge_id": 123}
        checks.append(path)
        return httpx.Response(403 if state == "unauthorized" else 200,
                              json={"status": "pending" if len(checks) == 1 else state})

    receipt = {"status": "pending", "knowledge_id": None if state == "missing_id" else 123}
    delete = AsyncMock(return_value=httpx.Response(202, json=receipt))

    @asynccontextmanager
    async def client(service, *, token):
        assert service == "config" and token == "fixture"
        yield SimpleNamespace(request=delete, get=lookup)

    monkeypatch.setattr(asset_cleanup, "client", client)
    assert await asset_cleanup.cleanup_registered_assets(owner_case_ids={"other"}) == []
    delete.assert_not_called()
    [result] = await asset_cleanup.cleanup_registered_assets(owner_case_ids={"mine"})
    if state == "foreign_target":
        delete.assert_not_called()
        assert checks == []
    else:
        delete.assert_awaited_once()
    assert result["result"] == expected
    assert mark.call_args.args == (section, key, expected)
    if state == "success":
        assert len(checks) == 2
    if state == "missing_id":
        assert checks == []


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_version", [None, 0, True])
async def test_relationship_requires_published_versions_before_binding(monkeypatch, bad_version):
    from shared.factories import agent

    @asynccontextmanager
    async def draft(identity, *, registry_role, **kwargs):
        agent_id = {"relationship_parent": 10, "relationship_child_a": 11, "relationship_child_b": 12}[registry_role]
        yield agent_id, {"agent_id": agent_id}

    api = SimpleNamespace(
        post=AsyncMock(side_effect=[
            httpx.Response(200, json={"version_no": 4}),
            httpx.Response(200, json={"version_no": 8 if bad_version is None else bad_version}),
            httpx.Response(200),
        ]),
        get=AsyncMock(return_value=httpx.Response(200, json=[11, 12])),
    )

    @asynccontextmanager
    async def client(service, *, token):
        yield api

    monkeypatch.setattr(agent, "_draft_agent", draft)
    monkeypatch.setattr(agent, "client", client)
    monkeypatch.setattr(agent, "register_asset", Mock())
    identity = SimpleNamespace(id="owner", access_token="fixture")
    if bad_version is None:
        assert await agent.prepare_relationship_agent(identity) == 10
        binding = api.post.await_args_list[2].kwargs["json"]
        assert set(binding) == {"agent_id", "related_agents", "expected_related_agents"}
        assert binding["expected_related_agents"] == []
        assert binding["agent_id"] == 10
        assert binding["related_agents"] == [{"agent_id": 11, "version_no": 4}, {"agent_id": 12, "version_no": 8}]
    else:
        with pytest.raises(agent.AssetDependencyError):
            await agent.prepare_relationship_agent(identity)
        assert api.post.await_count == 2
        agent.register_asset.assert_not_called()
    assert [call.args[0] for call in api.post.await_args_list[:2]] == ["/agent/11/publish", "/agent/12/publish"]


@pytest.mark.asyncio
async def test_relationship_cleanup_releases_parent_before_pinned_children(monkeypatch):
    entries = {
        f"relationship_{role}_id": {
            "source": "dynamic", "value": idx, "owner_case_id": "LOCAL-RELATIONSHIP-PREP",
            "cleanup": {"service": "config", "method": "DELETE", "path": f"/agent/{idx}"},
        }
        for idx, role in enumerate(("parent", "child_a", "child_b"), 1)
    }
    monkeypatch.setattr(asset_cleanup, "all_registered_assets", lambda: {"agents": entries})
    monkeypatch.setattr(asset_cleanup, "sign_in", AsyncMock(return_value=SimpleNamespace(access_token="fixture")))
    monkeypatch.setattr(asset_cleanup, "mark_asset_state", Mock())
    delete = AsyncMock(return_value=httpx.Response(200))

    @asynccontextmanager
    async def client(service, *, token):
        yield SimpleNamespace(request=delete)

    monkeypatch.setattr(asset_cleanup, "client", client)
    results = await asset_cleanup.cleanup_registered_assets(owner_case_ids={"LOCAL-RELATIONSHIP-PREP"})
    assert [record["key"] for record in results] == [
        "relationship_parent_id", "relationship_child_b_id", "relationship_child_a_id",
    ]
    assert all(record["result"] == "DELETED" for record in results)
    assert delete.await_count == 3


@pytest.mark.asyncio
async def test_user_automation_task_never_inherits_draft_author_permissions(monkeypatch):
    from shared.factories import automation

    user = SimpleNamespace(id="user", access_token="user-session", tenant_id="tenant1")
    author = SimpleNamespace(id="developer", access_token="author-session", tenant_id="tenant1")
    assets = Mock()
    calls = []

    @asynccontextmanager
    async def draft(identity, **kw):
        assert identity is author and kw["retain_for_batch"]
        assert kw["registry_role"] == "automation_seed"
        yield 7, {}

    async def request(path, json=None):
        calls.append(path)
        if path.endswith("/proposals"):
            assert json["agent_id"] == 7 and json["conversation_id"] == 8
            body = {"proposal_id": 9}
        else:
            body = {"task_id": 10}
        return httpx.Response(200, json={"data": body})

    @asynccontextmanager
    async def client(service, *, token, **kwargs):
        assert service == "runtime" and token == user.access_token
        yield SimpleNamespace(post=request, patch=request, get=request)

    conversation = AsyncMock(return_value=8)
    monkeypatch.setattr(automation, "_draft_agent", draft)
    monkeypatch.setattr(automation, "_create_conversation", conversation)
    monkeypatch.setattr(automation, "model_id", AsyncMock(return_value=11))
    monkeypatch.setattr(automation, "client", client)
    monkeypatch.setattr(automation, "register_asset", assets)
    assert await automation.prepare_automation_task(user, agent_owner=author) == 10
    conversation.assert_awaited_once_with(user, "Local automation fixture")
    assert calls[2:4] == ["/agent/automations/proposals/9/confirm", "/agent/automations/10/pause"]
    assert [(call.args[1], call.kwargs["cleanup"]["identity"]) for call in assets.call_args_list
            if "cleanup" in call.kwargs] == [("conversation_id", "user"), ("seeded_task_id", "user")]


@pytest.mark.asyncio
@pytest.mark.parametrize("foreign", [True, False])
async def test_import_fixture_approves_only_its_own_review(monkeypatch, foreign):
    from shared.factories import repository

    author = SimpleNamespace(id="author", access_token="author-session", tenant_id="tenant1")
    admin = SimpleNamespace(id="admin", access_token="reviewer-session", tenant_id="tenant1")
    assets = Mock()
    decisions = []

    @asynccontextmanager
    async def draft(identity, **kwargs):
        assert identity is author and kwargs["cleanup_identity"] == author.id
        yield 7, {}

    @asynccontextmanager
    async def client(service, *, token):
        async def post(path, json):
            if path.startswith("/reviews/"):
                assert token == admin.access_token
                decisions.append((path, json))
                return httpx.Response(200, json={"review_id": 9, "status": "approved", "repository_id": 10})
            assert token == author.access_token
            if path.endswith("/publish"):
                return httpx.Response(200, json={"version_no": 2})
            return httpx.Response(200, json={"review_id": 9, "source_resource_id": 8 if foreign else 7,
                                            "version_no": 2, "status": "pending_review"})

        yield SimpleNamespace(post=post, get=AsyncMock(return_value=httpx.Response(200)))

    monkeypatch.setattr(repository, "_draft_agent", draft)
    monkeypatch.setattr(repository, "_llm_id", AsyncMock(return_value=1))
    monkeypatch.setattr(repository, "register_asset", assets)
    monkeypatch.setattr(repository, "client", client)
    if foreign:
        with pytest.raises(AssertionError):
            await repository.prepare_agent_listing(author, admin)
        assert not decisions
        assets.assert_not_called()
    else:
        assert await repository.prepare_agent_listing(author, admin) == 10
        assert decisions == [("/reviews/9/decision", {"decision": "approve"})]
        assert assets.call_args.kwargs["cleanup"]["identity"] == admin.id


@pytest.mark.asyncio
async def test_agent_memory_cleanup_is_limited_to_same_tenant_manager(monkeypatch):
    from shared.factories import memory

    user = SimpleNamespace(id="user", tenant_id="tenant", access_token="test-session")
    admin = SimpleNamespace(id="admin", tenant_id="other")
    register = Mock()
    create = AsyncMock(return_value=httpx.Response(200, json={"memory_id": 12, "indexed": True}))

    @asynccontextmanager
    async def client(service, *, token, **kwargs):
        assert token == user.access_token
        yield SimpleNamespace(post=create)

    monkeypatch.setenv("RESULT_DIR", "case")
    monkeypatch.setattr(memory, "client", client)
    monkeypatch.setattr(memory, "get_test_asset", lambda *_: 7)
    monkeypatch.setattr(memory, "write_case_evidence", Mock())
    monkeypatch.setattr(memory, "register_asset", register)
    with pytest.raises(ValueError, match="same tenant"):
        await memory._create_agent_memory(user, "fixture", manager=admin)
    create.assert_not_called()
    admin.tenant_id = user.tenant_id
    assert await memory._create_agent_memory(user, "fixture", manager=admin) == 12
    assert register.call_args.kwargs["cleanup"] == {
        "kind": "delete_owned_memory", "identity": "admin", "memory_id": 12,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("added", [True, False])
async def test_aidp_group_releases_only_added_member_before_group(monkeypatch, added):
    from importlib.util import module_from_spec, spec_from_file_location

    path = Path(__file__).resolve().parents[3] / "cases/AGT-AUTO-7A2120E630C381C7/test.py"
    spec = spec_from_file_location("aidp_group_case", path)
    case = module_from_spec(spec)
    spec.loader.exec_module(case)
    admin = SimpleNamespace(access_token="admin", tenant_id="tenant")
    dev = SimpleNamespace(user_id="developer")
    api = SimpleNamespace(
        post=AsyncMock(side_effect=[
            httpx.Response(201, json={"data": {"group_id": 42}}),
            httpx.Response(200 if added else 403, json={}, request=httpx.Request("POST", "http://fixture/groups/42/members")),
        ]),
        delete=AsyncMock(return_value=httpx.Response(200)),
    )

    @asynccontextmanager
    async def client(service, *, token):
        assert (service, token) == ("config", "admin")
        yield api

    monkeypatch.setattr(case, "client", client)
    for name in ("register_owned_http", "register_asset", "mark_asset_state"):
        monkeypatch.setattr(case, name, Mock())
    lifecycle = case.aidp_dev_group.__wrapped__(admin, dev)
    if added:
        await anext(lifecycle)
        await lifecycle.aclose()
    else:
        with pytest.raises(AssertionError):
            await anext(lifecycle)
    paths = ["/groups/42/members/developer", "/groups/42"] if added else ["/groups/42"]
    assert [call.args[0] for call in api.delete.await_args_list] == paths
    assert [call.args[3] for call in case.register_owned_http.call_args_list] == paths[::-1]
    assert case.mark_asset_state.call_count == len(paths)


@pytest.mark.asyncio
@pytest.mark.parametrize("recovers", [True, False])
async def test_worker_retry_requires_actual_deletion_success(monkeypatch, recovers):
    monkeypatch.setattr(asset_cleanup.asyncio, "sleep", AsyncMock())
    original = httpx.Response(202, json={"status": "pending", "knowledge_id": 123})
    blocked = httpx.Response(200, json={"status": "blocked", "phase": "files", "reason": "authorization"})
    sequence = [blocked] * 35 + [httpx.Response(200, json={"status": "success"})] if recovers else [blocked] * 91
    api = SimpleNamespace(get=AsyncMock(side_effect=sequence))
    record = {}
    if recovers:
        await asset_cleanup.confirm_index_deletion(api, "/indices/owned", original, record)
        assert record["deletion_status"] == "success"
    else:
        with pytest.raises(TimeoutError, match="blocked"):
            await asset_cleanup.confirm_index_deletion(api, "/indices/owned", original, record)
    assert record["deletion_block_reason"] == "authorization"
    assert api.get.await_count == len(sequence)
    for call in api.get.await_args_list:
        assert call.args == ("/indices/owned/deletion",)
        assert call.kwargs == {"params": {"knowledge_id": 123}}


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupted", [False, True])
async def test_ingestion_outage_restores_exact_uploaded_bytes(monkeypatch, interrupted):
    import hashlib
    from contextlib import nullcontext
    from d5.scenarios import scenario_reliability_deployment_special as recovery
    from shared import postgres
    from shared.factories import object_storage

    @asynccontextmanager
    async def context(*args, **kwargs):
        yield {"index_name": "test-index"}

    @asynccontextmanager
    async def service(*args, **kwargs):
        yield api

    api = SimpleNamespace(delete=AsyncMock(return_value=httpx.Response(
        200, json={"status": "success", "scope": "full", "lifecycle_deleted": True},
    )))
    marked = Mock()
    monkeypatch.setattr(recovery, "mark_asset_state", marked)
    data = b"owned"
    source = {"Body": SimpleNamespace(read=lambda: data), "ETag": "version",
              "ContentType": "text/plain", "Metadata": {}}
    s3 = Mock()
    s3.get_object.return_value = source
    s3.put_object.return_value = {"ETag": "version"}
    storage = SimpleNamespace(_storage_client=SimpleNamespace(client=s3))
    monkeypatch.setattr(object_storage, "configured_product_storage", lambda: nullcontext(storage))
    monkeypatch.setattr(postgres, "apply_product_postgres_env", Mock())
    monkeypatch.setattr(recovery, "destructive_deployment_enabled", Mock())
    monkeypatch.setattr(recovery, "temporary_knowledge_base", context)
    monkeypatch.setattr(recovery, "client", service)
    uploads = [
        {"record": {"file_id": file_id}, "object_name": key,
         "payload": {"uploaded_filenames": ["owned.txt"]}}
        for file_id, key in (("123", "owned.txt"), ("456", "new/owned.txt"))
    ]
    upload = AsyncMock(side_effect=uploads)
    monkeypatch.setattr(recovery, "_upload_kb_file", upload)
    monkeypatch.setattr(recovery, "_owned_file_state", Mock(side_effect=[
        {"status": "UPLOADED", "key": item["object_name"], "bucket": "test",
         "sha256": hashlib.sha256(data).hexdigest()} for item in uploads
    ]))
    process = AsyncMock(side_effect=TimeoutError if interrupted else [
        {"status": "FAILED", "error": "CLEANSE_FAILED", "cleanse": "failed", "task_id": "old"},
        {"status": "COMPLETED", "error": None, "task_id": "new"},
    ])
    monkeypatch.setattr(recovery, "_process_owned_file", process)
    with pytest.raises(TimeoutError) if interrupted else nullcontext():
        await recovery._data_process_recovery(SimpleNamespace(access_token="fixture"))
    s3.delete_object.assert_called_once_with(Bucket="test", Key="owned.txt")
    s3.put_object.assert_called_once_with(Bucket="test", Key="owned.txt", Body=data,
                                         ContentType="text/plain", Metadata={}, IfNoneMatch="*")
    assert process.await_count == upload.await_count == (1 if interrupted else 2)
    if interrupted:
        api.delete.assert_not_awaited()
        marked.assert_not_called()
    else:
        api.delete.assert_awaited_once_with(
            "/indices/test-index/documents", params={"file_id": "123", "scope": "full"},
        )
        marked.assert_called_once_with("knowledge_files", "123", "DELETED")
        assert [call.args[2] for call in process.await_args_list] == uploads


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["configurable", "d4_created"])
async def test_only_marketplace_source_is_private(monkeypatch, role):
    from shared import asset_registry
    from shared.factories import skill

    author = SimpleNamespace(id="tenant_a_dev", access_token="author")
    created = {}

    async def post(path, json):
        assert path == "/skills"
        created.update(json)
        return httpx.Response(201, json={"name": json["name"], "skill_id": 15})

    async def get(path):
        assert path == "/skills/" + created["name"]
        return httpx.Response(200, json={"name": created["name"]})

    @asynccontextmanager
    async def client(service, *, token):
        assert (service, token) == ("config", "author")
        yield SimpleNamespace(get=get, post=post)

    monkeypatch.setattr(skill, "client", client)
    monkeypatch.setattr(asset_registry, "all_registered_assets", lambda: {})
    monkeypatch.setattr(asset_registry, "runtime_dir", lambda: None)
    monkeypatch.setattr(asset_registry, "register_asset", Mock())
    await skill.prepare_skill(author, role=role, cleanup_identity=author.id, owner="fixture")
    if role == "d4_created":
        assert created["ingroup_permission"] == "PRIVATE" and created["group_ids"] == []
    else:
        assert "ingroup_permission" not in created and "group_ids" not in created


@pytest.mark.asyncio
async def test_unpublish_owned_skill_before_deleting_source(monkeypatch):
    def entry(identity, method, path, **body):
        return {"source": "dynamic", "value": "one", "owner_case_id": "PW-SKILL-02",
                "cleanup": {"service": "config", "identity": identity, "method": method, "path": path, **body}}

    monkeypatch.setattr(asset_cleanup, "all_registered_assets", lambda: {
        "owned_skill_listings": {"7": entry("reviewer", "PATCH", "/repository/skill/7/status",
                                            json={"status": "not_shared"})},
        "skills": {"source": entry("author", "DELETE", "/skills/one")},
    })
    monkeypatch.setattr(asset_cleanup, "sign_in", AsyncMock(side_effect=lambda name: SimpleNamespace(access_token=name)))
    monkeypatch.setattr(asset_cleanup, "mark_asset_state", Mock())
    calls = []

    @asynccontextmanager
    async def client(service, *, token):
        async def request(method, path, **kwargs):
            calls.append((token, method, path, kwargs.get("json")))
            return httpx.Response(200)
        yield SimpleNamespace(request=request)

    monkeypatch.setattr(asset_cleanup, "client", client)
    results = await asset_cleanup.cleanup_registered_assets()
    assert all(item["result"] == "DELETED" for item in results)
    assert calls == [
        ("reviewer", "PATCH", "/repository/skill/7/status", {"status": "not_shared"}),
        ("author", "DELETE", "/skills/one", None),
    ]


@pytest.mark.asyncio
async def test_deletion_retries_only_transient_receipt_errors(monkeypatch):
    monkeypatch.setattr(asset_cleanup.asyncio, "sleep", AsyncMock())
    original = httpx.Response(202, json={"status": "pending", "knowledge_id": 123})
    api = SimpleNamespace(get=AsyncMock(side_effect=[
        httpx.ReadTimeout("read"), httpx.Response(503),
        httpx.Response(200, json={"status": "pending", "phase": "files"}),
        httpx.Response(200, json={"status": "success"}),
    ]))
    record = {}
    await asset_cleanup.confirm_index_deletion(api, "/indices/owned", original, record)
    assert record["deletion_phase"] == "files"
    assert record["deletion_polls"] == 4
    assert record["deletion_status"] == "success"
    api.get = AsyncMock(return_value=httpx.Response(403))
    with pytest.raises(RuntimeError, match="lookup failed"):
        await asset_cleanup.confirm_index_deletion(api, "/indices/owned", original)
    api.get.assert_awaited_once()
