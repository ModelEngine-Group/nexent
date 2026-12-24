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
