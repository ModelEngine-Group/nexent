# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""MCP repository saves must compensate only their own committed OpenAPI writes."""

import sys
from types import ModuleType
from unittest.mock import AsyncMock, Mock

import pytest
import requests
from sqlalchemy import JSON, create_engine
from sqlalchemy.orm import sessionmaker

from contracts.errors.exceptions import (
    MCPConnectionError, MCPNameIllegal, McpNameConflictError, McpNotFoundError, McpValidationError,
)
from infrastructure.rdb.base import SCHEMA
from management.db.mcp import remote
from management.db.tool import outer_api
from management.services.mcp import openapi, registration, service


INVALID = {"openapi": "3.0.3", "foo": "bar"}
VALID = {
    "openapi": "3.0.3",
    "info": {"title": "Demo", "version": "1"},
    "paths": {"/ping": {"get": {"operationId": "ping", "responses": {"200": {"description": "OK"}}}}},
}


@pytest.fixture
def services(monkeypatch, mocker):
    # Each DAO call commits independently, as it must for the MCP process to see the write.
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {SCHEMA: None}})
    compiler = engine.dialect.type_compiler_cls
    monkeypatch.setattr(compiler, "visit_JSONB", compiler.visit_JSON, raising=False)
    monkeypatch.setattr(compiler, "visit_BIGINT", compiler.visit_INTEGER)
    outer_api.OuterApiService.__table__.create(engine)
    monkeypatch.setattr(outer_api, "get_db_session", sessionmaker(engine).begin)
    config = ModuleType("management.services.tool.configuration")
    config.try_lock = Mock(return_value=1)
    with engine.connect() as connection:
        connection.connection.create_function("hashtextextended", 2, lambda key, seed: key)
        connection.connection.create_function("pg_try_advisory_xact_lock", 1, config.try_lock)
    config.update_tool_list = AsyncMock()
    monkeypatch.setitem(sys.modules, config.__name__, config)
    mocker.patch.object(registration, "check_mcp_name_exists", return_value=False)
    config.create = mocker.patch.object(registration, "create_mcp_record", return_value=21)
    config.post = mocker.patch.object(openapi.requests, "post")
    config.post.return_value.json.return_value = {"status": "success", "data": {"target_registered": False}}
    mocker.patch.object(openapi.time, "sleep")
    yield config
    engine.dispose()


async def add(spec=INVALID):
    return await registration.add_mcp_service(
        tenant_id="tenant", user_id="user", name="demo", description="New description", source="local",
        server_url="https://new.invalid", tags=[], authorization_token=None, custom_headers={"X-Test": "new"},
        container_config=None, registry_json=None, config_json=spec,
    )


@pytest.mark.asyncio
async def test_another_add_for_the_same_tenant_and_name_cannot_replace_inflight_write(services):
    existing = outer_api.create_openapi_service("demo", VALID, "https://old.invalid", "tenant", "owner")
    services.try_lock.return_value = 0
    with pytest.raises(MCPNameIllegal):
        await add()
    services.try_lock.assert_called_once_with("openapi-add:tenant:demo")
    assert outer_api.query_services_by_tenant("tenant") == [existing]
    services.post.assert_not_called()
    services.create.assert_not_called()


@pytest.mark.asyncio
async def test_rejected_add_leaves_no_service_and_can_retry(services):
    with pytest.raises(McpValidationError, match="^OpenAPI service registration failed$"):
        await add()
    assert services.post.call_args.kwargs["params"] == {"tenant_id": "tenant", "target_service_name": "demo"}
    assert outer_api.query_services_by_tenant("tenant") == []
    services.create.assert_not_called()
    services.update_tool_list.assert_not_awaited()

    services.post.return_value.json.return_value = {"data": {"registered": 1, "skipped": 2, "target_registered": True}}
    assert await add(VALID) == 21
    assert len(outer_api.query_available_services("tenant")) == 1
    assert services.create.call_args.kwargs["mcp_data"]["registry_json"] == {"_toolNames": ["ping"]}
    services.update_tool_list.assert_awaited_once_with(tenant_id="tenant", user_id="user", refresh_openapi=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("available, headers", [(True, {"X-Test": "original"}), (False, None)])
async def test_restore_exact_previous_row_without_affecting_other_services(services, available, headers):
    for tenant, name in [("tenant", "demo"), ("tenant", "other"), ("other", "demo")]:
        outer_api.create_openapi_service(
            name, VALID, "https://old.invalid", tenant, "owner", description="Previous", headers_template=headers
        )
    outer_api.update_service("demo", {"is_available": available}, "tenant", "editor")
    original = outer_api.query_services_by_tenant("tenant")
    other = outer_api.query_services_by_tenant("other")

    with pytest.raises(McpValidationError):
        await add()

    assert outer_api.query_services_by_tenant("tenant") == original
    assert outer_api.query_services_by_tenant("other") == other
    services.create.assert_not_called()


@pytest.mark.asyncio
async def test_failed_registration_cannot_overwrite_newer_edit(services):
    def edit_during_registration(*args, **kwargs):
        outer_api.update_service("demo", {"openapi_json": VALID}, "tenant", "new-editor")
        return services.post.return_value

    services.post.side_effect = edit_during_registration
    with pytest.raises(McpValidationError):
        await add()
    preserved = outer_api.query_service_by_name("demo", "tenant")
    assert preserved["updated_by"] == "new-editor"
    assert preserved["openapi_json"] == VALID


@pytest.mark.asyncio
@pytest.mark.parametrize("data", [{"error": "internal details"}, {"registered": 1}, None])
async def test_missing_target_acknowledgement_rolls_back(services, data):
    services.post.return_value.json.return_value = {"data": data}
    with pytest.raises(MCPConnectionError) as error:
        await add()
    assert "internal details" not in str(error.value)
    assert outer_api.query_services_by_tenant("tenant") == []
    services.create.assert_not_called()
    services.update_tool_list.assert_not_awaited()


@pytest.mark.asyncio
async def test_transport_failure_reverts_before_a_single_reconciliation_attempt(services):
    rows_seen = []

    def timeout(*args, **kwargs):
        rows_seen.append(len(outer_api.query_available_services("tenant")))
        raise requests.Timeout("private transport details")

    services.post.side_effect = timeout
    with pytest.raises(MCPConnectionError, match="^Could not confirm OpenAPI service registration$"):
        await add(VALID)
    assert rows_seen == [1, 1, 1, 0]
    services.create.assert_not_called()
    services.update_tool_list.assert_not_awaited()


@pytest.mark.asyncio
async def test_mcp_record_failure_reverts_and_resyncs_after_registration(services):
    services.post.return_value.json.return_value = {"data": {"target_registered": True}}
    services.create.side_effect = RuntimeError("record failed")
    with pytest.raises(RuntimeError, match="record failed"):
        await add(VALID)
    assert outer_api.query_services_by_tenant("tenant") == []
    assert services.post.call_count == 2
    assert services.post.call_args.kwargs["params"] == {"tenant_id": "tenant"}
    services.update_tool_list.assert_not_awaited()


@pytest.mark.asyncio
async def test_catalog_failure_does_not_remove_registered_service(services):
    services.post.return_value.json.return_value = {"data": {"target_registered": True}}
    services.update_tool_list.side_effect = RuntimeError("catalog unavailable")
    assert await add(VALID) == 21
    assert len(outer_api.query_available_services("tenant")) == 1
    assert services.post.call_count == 1


@pytest.fixture
def editor(services, mocker):
    record = {
        "mcp_id": 21, "mcp_name": "demo", "mcp_server": "https://old.invalid",
        "config_json": VALID, "registry_json": {"_toolNames": ["ping"], "version": "1"},
        "enabled": False, "custom_headers": {"X-Test": "old"},
    }
    outer_api.create_openapi_service(
        "demo", VALID, record["mcp_server"], "tenant", "owner", headers_template=record["custom_headers"]
    )
    services.record = record
    mocker.patch.object(service, "require_mcp_edit", return_value=record)
    mocker.patch.object(service, "check_mcp_name_exists", return_value=False)
    services.save = mocker.patch.object(service, "update_mcp_record_manage_fields_by_id")

    def edit(**changes):
        args = dict(
            tenant_id="tenant", user_id="user", mcp_id=21, new_name="demo", server_url=record["mcp_server"],
            custom_headers=record["custom_headers"], config_json=VALID, description="Edited", tags=["new"],
            authorization_token=None, market_id=None,
        )
        return service.update_mcp_service(**{**args, **changes})

    return edit


@pytest.mark.parametrize("name", ["demo", "renamed"])
def test_edit_rejection_restores_original_registration_and_skips_record_and_grant(services, editor, name):
    before = outer_api.query_services_by_tenant("tenant")
    with pytest.raises(McpValidationError, match="OpenAPI service registration failed"):
        editor(new_name=name, config_json=INVALID, custom_headers={}, server_url="https://changed.invalid")
    assert outer_api.query_services_by_tenant("tenant") == before
    services.save.assert_not_called()
    assert services.post.call_args.kwargs["params"]["target_service_name"] == name


def test_metadata_and_reordered_json_skip_registration(services, editor):
    editor(config_json=dict(reversed(list(VALID.items()))), server_url=None, custom_headers=None)
    services.save.assert_called_once()
    assert services.save.call_args.kwargs["server_url"] == services.record["mcp_server"]
    assert services.save.call_args.kwargs["custom_headers"] == services.record["custom_headers"]
    services.post.assert_not_called()
    services.try_lock.assert_not_called()


@pytest.mark.parametrize("changes", [
    {"new_name": "renamed"}, {"custom_headers": {}}, {"server_url": "https://new.invalid"},
    {"config_json": {**VALID, "paths": {}}},
])
def test_runtime_edits_register_and_keep_other_metadata(services, editor, changes):
    services.post.return_value.json.return_value = {"data": {"target_registered": True}}
    previous = outer_api.query_service_by_name("demo", "tenant")
    editor(**changes)
    name = changes.get("new_name", "demo")
    assert services.post.call_count == 1
    assert services.post.call_args.kwargs["params"]["target_service_name"] == name
    row, = outer_api.query_services_by_tenant("tenant")
    assert row["id"] == previous["id"] and row["mcp_service_name"] == name
    assert row["server_url"] == changes.get("server_url", previous["server_url"])
    assert (row["headers_template"] or {}) == changes.get("custom_headers", {"X-Test": "old"})
    saved = services.save.call_args.kwargs
    assert saved["registry_json"] == {"version": "1", "_toolNames": [] if "config_json" in changes else ["ping"]}
    assert "enabled" not in saved


def test_failed_record_write_after_rename_restores_mount_and_database(services, editor):
    services.post.return_value.json.return_value = {"data": {"target_registered": True}}
    services.save.side_effect = RuntimeError("grant conflict")
    before = outer_api.query_services_by_tenant("tenant")
    with pytest.raises(RuntimeError, match="grant conflict"):
        editor(new_name="renamed")
    assert outer_api.query_services_by_tenant("tenant") == before
    assert services.post.call_count == 2
    assert services.post.call_args.kwargs["params"] == {"tenant_id": "tenant"}


def test_rename_does_not_claim_an_independently_imported_service(services, editor):
    outer_api.create_openapi_service("taken", VALID, "https://another.invalid", "tenant", "owner")
    before = outer_api.query_services_by_tenant("tenant")
    with pytest.raises(McpNameConflictError):
        editor(new_name="taken")
    assert outer_api.query_services_by_tenant("tenant") == before
    services.post.assert_not_called()
    services.save.assert_not_called()


def test_legacy_invalid_service_allows_metadata_and_grant_only_changes(services, editor):
    services.record.update(config_json=INVALID, custom_headers=None)
    editor(config_json=INVALID, custom_headers={})
    editor(new_name=None, config_json=None, server_url=None, grant={"scope": "groups", "items": []})
    assert services.save.call_count == 2
    services.post.assert_not_called()


def test_rename_conflict_on_second_lock_does_not_change_either_record(services, editor):
    services.try_lock.side_effect = [True, False]
    with pytest.raises(McpNameConflictError):
        editor(new_name="another")
    assert outer_api.query_service_by_name("demo", "tenant") is not None
    assert outer_api.query_service_by_name("another", "tenant") is None
    services.post.assert_not_called()
    services.save.assert_not_called()


def test_missing_edit_acknowledgement_restores_headers_and_reconciles(services, editor):
    services.post.return_value.json.return_value = {"data": {"registered": 1}}
    before = outer_api.query_services_by_tenant("tenant")
    with pytest.raises(MCPConnectionError):
        editor(custom_headers={"X-Trace": "changed"})
    assert outer_api.query_services_by_tenant("tenant") == before
    assert services.post.call_count == 2
    services.save.assert_not_called()


@pytest.fixture
def persisted_editor(services, editor, monkeypatch):
    # SQLite has no PostgreSQL text array type. Store tags as JSON in the test database.
    monkeypatch.setattr(remote.McpRecord.__table__.c.tags, "type", JSON())
    monkeypatch.setattr(remote, "get_db_session", outer_api.get_db_session)
    with remote.get_db_session() as session:
        remote.McpRecord.__table__.create(session.get_bind())
        session.add(remote.McpRecord(tenant_id="tenant", **services.record))
    services.save.side_effect = remote.update_mcp_record_manage_fields_by_id
    services.post.return_value.json.return_value = {"data": {"target_registered": True}}
    return editor


@pytest.mark.parametrize("change, error", [
    ({"mcp_server": "https://concurrent.invalid"}, McpNameConflictError),
    ({"delete_flag": "Y"}, McpNotFoundError),
])
def test_stale_edit_restores_registration_before_replacing_grants(services, persisted_editor, mocker, change, error):
    before = outer_api.query_services_by_tenant("tenant")
    replace = mocker.patch.object(remote, "replace_mcp_grant")
    with remote.get_db_session() as session:
        session.query(remote.McpRecord).filter_by(mcp_id=21).update(change)

    with pytest.raises(error):
        persisted_editor(new_name="renamed", grant={"scope": "groups", "items": []})

    assert outer_api.query_services_by_tenant("tenant") == before
    assert services.post.call_count == 2
    replace.assert_not_called()
    with remote.get_db_session() as session:
        row = session.get(remote.McpRecord, 21)
        assert row.mcp_name == "demo"
        assert all(getattr(row, key) == value for key, value in change.items())


def test_registered_edit_persists_definition_without_resetting_service(services, persisted_editor):
    updated = {**VALID, "info": {"title": "Updated", "version": "2"}}
    assert persisted_editor(config_json=updated) is True

    with remote.get_db_session() as session:
        row = session.get(remote.McpRecord, 21)
        assert row.config_json == updated
        assert row.registry_json == services.record["registry_json"]
        assert row.enabled is False
    assert outer_api.query_service_by_name("demo", "tenant")["openapi_json"]["info"] == updated["info"]


def test_rename_retains_tool_ids_and_only_retires_removed_operations(services):
    from types import SimpleNamespace

    from management.db.mcp.remote import _sync_openapi_tool_names
    from management.db.models import ToolInfo

    with outer_api.get_db_session() as session:
        ToolInfo.__table__.create(session.get_bind())
        for tool_id, tenant, name in [
            (1, "tenant", "old_ping"), (2, "tenant", "old_removed"),
            (3, "tenant", "old_other_ping"), (4, "other", "old_ping"),
        ]:
            session.add(ToolInfo(
                tool_id=tool_id, author=tenant, name=name, origin_name=name, class_name=name,
                source="mcp", usage="outer-apis", is_available=True,
            ))
        session.flush()
        record = SimpleNamespace(
            tenant_id="tenant", mcp_name="old", registry_json={"_toolNames": ["ping", "removed"]},
        )
        _sync_openapi_tool_names(session, record, "new-name", {"_toolNames": ["ping"]}, "user")
        session.flush()
        rows = session.query(ToolInfo).order_by(ToolInfo.tool_id).all()
        assert [(row.tool_id, row.name, row.origin_name, row.is_available) for row in rows] == [
            (1, "new_name_ping", "new-name_ping", True),
            (2, "old_removed", "old_removed", False),
            (3, "old_other_ping", "old_other_ping", True),
            (4, "old_ping", "old_ping", True),
        ]
