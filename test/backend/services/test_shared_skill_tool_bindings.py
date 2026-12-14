# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from contracts.errors.exceptions import AgentDraftEditError, ResourceBindingError, ValidationError
from contracts.skill import SkillInstanceInfoRequest
from contracts.tool import ToolInstanceInfoRequest
from management.db.models import SkillInfo, SkillInstance, ToolInfo, ToolInstance
from management.services.skill import shared_tool


def test_selected_tool_ids_match_tool_id_type_and_allow_legacy_null():
    dialect = postgresql.dialect()
    selected = SkillInstance.__table__.c.selected_tool_ids
    tool_id = ToolInfo.__table__.c.tool_id
    assert selected.nullable
    assert selected.type.compile(dialect=dialect) == f"{tool_id.type.compile(dialect=dialect)}[]"


@pytest.fixture
def bindings(mocker):
    session = mocker.Mock()
    mocker.patch.object(shared_tool, "get_db_session", side_effect=lambda *_: nullcontext(session))
    mocker.patch.object(shared_tool, "lock_agent_versions", return_value=[object()])
    mocker.patch.object(shared_tool, "require_skill_allowed")
    mocker.patch.object(shared_tool, "require_tool_allowed")
    mocker.patch.object(shared_tool, "shared_write_enabled", return_value=True)
    tool_write = mocker.patch.object(
        shared_tool, "create_or_update_tool_by_tool_info",
        side_effect=lambda request, *_args, **_kwargs: request.model_dump(),
    )
    skill_write = mocker.patch.object(
        shared_tool, "create_or_update_skill_by_skill_info",
        side_effect=lambda request, *_args, **_kwargs: request,
    )
    return session, tool_write, skill_write


def search_tool():
    return ToolInfo(tool_id=7, name="tavily_search", params=[
        {"name": "tavily_api_key", "type": "string", "optional": False},
        {"name": "max_results", "type": "integer", "default": 5},
    ])


def official_skill(package="search-web-tavily"):
    return SkillInfo(skill_id=71, skill_name=package, official_package={"name": package})


class ScalarRows(list):
    def all(self):
        return list(self)


def rows(*values):
    return ScalarRows(values)


@pytest.mark.parametrize("agent_id", [None, 42])
def test_skill_reads_tool_values_and_redacts_secret_fields(bindings, agent_id):
    session, *_ = bindings
    session.scalar.return_value = search_tool()
    session.scalars.side_effect = [
        rows(7), rows(ToolInstance(params={"tavily_api_key": "secret", "max_results": 0})),
    ]
    result = shared_tool.project_skill_config(
        {"skill_id": 71, "config_source": "tool"}, "tenant", agent_id=agent_id,
    )
    assert result["tool_id"] == 7
    schemas = {item["name"]: item for item in result["config_schemas"]}
    assert schemas["max_results"]["type"] == "number"
    assert schemas["tavily_api_key"]["sensitive"] and schemas["tavily_api_key"]["required"]
    assert "tavily_api_key" not in result["config_values"]
    assert result["configured_fields"] == (["tavily_api_key"] if agent_id else [])
    if agent_id:
        assert result["config_values"] == {"max_results": 0}


def test_tool_edit_uses_skill_values_then_becomes_explicit(bindings):
    session, write, _ = bindings
    session.scalar.side_effect = [official_skill(), search_tool()]
    current = ToolInstance(enabled=True, is_skill_dependency_only=True, params={"tavily_api_key": "secret"})
    session.scalars.side_effect = [rows(current), rows("search-web-tavily")]
    result = shared_tool.save_scoped_tool(
        ToolInstanceInfoRequest(agent_id=42, tool_id=7, enabled=True, params={"max_results": 0}), "tenant", "editor",
    )
    assert result["tool_instance"]["params"] == {"max_results": 0}
    assert result["configured_fields"] == ["tavily_api_key"]
    assert write.call_args.args[0].params == {"tavily_api_key": "secret", "max_results": 0}
    assert write.call_args.kwargs == {"db_session": session, "is_skill_dependency_only": False}


@pytest.mark.parametrize("package,enabled,error", [
    (None, True, None),
    ("search-web-tavily", True, "official_skill_rollout_disabled"),
    ("search-web-tavily", False, None),
    (None, False, None),
])
def test_tool_save_respects_package_ownership(bindings, package, enabled, error):
    session, write, _ = bindings
    session.scalar.side_effect = [official_skill(), search_tool()]
    current = ToolInstance(enabled=True, is_skill_dependency_only=False, params={"tavily_api_key": "secret"})
    session.scalars.side_effect = [rows(current), rows(*([package] if package else []))]
    shared_tool.shared_write_enabled.return_value = False
    request = ToolInstanceInfoRequest(agent_id=42, tool_id=7, enabled=enabled, params={"max_results": 2})
    if error:
        with pytest.raises(ResourceBindingError, match=error):
            shared_tool.save_scoped_tool(request, "tenant", "editor")
        write.assert_not_called()
    else:
        shared_tool.save_scoped_tool(request, "tenant", "editor")
        assert write.call_args.args[0].enabled == (enabled or bool(package))
        assert write.call_args.kwargs["is_skill_dependency_only"] is bool(package)


@pytest.mark.parametrize("explicit", [False, True])
def test_skill_edit_persists_options_in_existing_tool_record(bindings, explicit):
    session, write_tool, write_skill = bindings
    session.scalar.side_effect = [official_skill(), search_tool()]
    current = ToolInstance(enabled=True, is_skill_dependency_only=not explicit, params={"tavily_api_key": "secret"})
    session.scalars.side_effect = [rows(), rows(7), rows(current), rows()]
    saved = shared_tool.save_skill_binding(
        SkillInstanceInfoRequest(agent_id=42, skill_id=71, config_values={"max_results": 3}), "tenant", "editor",
    )
    assert saved["uses_shared_tool_config"] is True
    assert saved["config_values"] is None
    assert write_tool.call_args.args[0].params == {"tavily_api_key": "secret", "max_results": 3}
    assert write_tool.call_args.kwargs["is_skill_dependency_only"] is not explicit
    assert write_tool.call_args.kwargs["db_session"] is write_skill.call_args.kwargs["db_session"] is session


@pytest.mark.parametrize("dependency_only,packages,expected", [
    (True, [], False), (False, [], True), (True, ["another-package"], True),
])
def test_disabling_skill_releases_only_its_unshared_dependency(bindings, dependency_only, packages, expected):
    session, tool_write, _ = bindings
    session.scalar.return_value = official_skill()
    current = SkillInstance(enabled=True, uses_shared_tool_config=True)
    tool = ToolInstance(enabled=True, is_skill_dependency_only=dependency_only)
    session.scalars.side_effect = [rows(current), rows(7), rows(tool), rows(*packages)]
    saved = shared_tool.save_skill_binding({"agent_id": 42, "skill_id": 71, "enabled": False}, "tenant", "editor")
    assert saved["uses_shared_tool_config"] is True
    assert tool.enabled is expected
    assert tool.updated_by == (None if expected else "editor")
    tool_write.assert_not_called()


@pytest.mark.parametrize("scenario", ["published", "custom", "disabled_rollout", "existing", "duplicate", "no_draft"])
def test_binding_fallback_and_conflicts(bindings, scenario):
    session, write_tool, write_skill = bindings
    request = {"agent_id": 42, "skill_id": 71, "enabled": True}
    current = SkillInstance(skill_id=71, enabled=True, uses_shared_tool_config=True)
    session.scalar.return_value = official_skill()
    session.scalars.return_value = rows()
    if scenario == "published":
        request["version_no"] = 3
    elif scenario == "custom":
        session.scalar.return_value = None
    elif scenario in {"disabled_rollout", "existing"}:
        shared_tool.shared_write_enabled.return_value = False
        if scenario == "existing":
            session.scalars.return_value = rows(current)
    elif scenario == "duplicate":
        session.scalars.return_value = rows(current, current)
    else:
        shared_tool.lock_agent_versions.return_value = []
    errors = {"disabled_rollout": "official_skill_rollout_disabled", "duplicate": "duplicate_resource_binding"}
    if scenario == "no_draft":
        with pytest.raises(AgentDraftEditError, match="agent_not_found"):
            shared_tool.save_skill_binding(request, "tenant", "editor")
    elif scenario in errors:
        with pytest.raises(ResourceBindingError, match=errors[scenario]):
            shared_tool.save_skill_binding(request, "tenant", "editor")
    else:
        saved = shared_tool.save_skill_binding(request, "tenant", "editor")
        assert saved["skill_id"] == 71
        if scenario == "published":
            assert write_skill.call_args.kwargs == {"version_no": 3}
        if scenario == "existing":
            assert saved["enabled"] is True
            write_skill.assert_not_called()
    write_tool.assert_not_called()


def test_email_skill_records_only_enabled_operation_and_releases_previous_one(bindings):
    session, write_tool, _ = bindings
    send = ToolInfo(tool_id=8, name="send_email", params=[
        {"name": name, "type": "string", "optional": False} for name in ("smtp_server", "username", "password")
    ])
    current = SkillInstance(enabled=True, uses_shared_tool_config=True, selected_tool_ids=[7])
    receive_binding = ToolInstance(enabled=True, is_skill_dependency_only=True)
    session.scalar.side_effect = [
        official_skill("email-utils"), ToolInfo(tool_id=7, name="get_email"), send,
    ]
    session.scalars.side_effect = [
        rows(current), rows(7, 8), rows(), rows(),
        rows(receive_binding), rows(),
    ]
    values = {"smtp_server": "mail.example", "username": "test", "password": "secret"}
    fields = {"email_receive_enabled": False, "email_send_enabled": True}
    fields.update({f"email_send__{name}": value for name, value in values.items()})
    result = shared_tool.save_skill_binding(
        {"agent_id": 42, "skill_id": 71, "config_values": fields}, "tenant", "editor",
    )
    assert result["selected_tool_ids"] == [8]
    assert result["config_values"] is None
    assert write_tool.call_args.args[0].tool_id == 8
    assert write_tool.call_args.args[0].params == values
    assert receive_binding.enabled is False


def test_email_projection_and_legacy_binding_keep_operation_choices(bindings):
    session, _, skill_write = bindings
    receive = ToolInfo(tool_id=7, name="get_email", params=[{"name": "password", "type": "string"}])
    session.scalar.side_effect = [official_skill("email-utils"), receive, None]
    legacy = SkillInstance(skill_id=71, enabled=True, uses_shared_tool_config=False)
    session.scalars.side_effect = [
        rows(legacy), rows(7, 8), rows(ToolInstance(params={"password": "secret"})),
    ]
    result = shared_tool.save_skill_binding({"agent_id": 42, "skill_id": 71}, "tenant", "editor")
    assert result["uses_shared_tool_config"] is False
    skill_write.assert_not_called()
    skill = {"skill_id": 71, "config_source": "tool", "official_package_name": "email-utils"}
    assert shared_tool.project_skill_config(skill, "tenant", version_no=1, instance={"uses_shared_tool_config": True}) is None
    result = shared_tool.project_skill_config(skill, "tenant", agent_id=42, instance={"selected_tool_ids": [7]})
    assert result["config_values"] == {"email_receive_enabled": True}
    assert result["configured_fields"] == ["email_receive__password"]


@pytest.mark.parametrize("scope", ["unrelated", "stale", "official"])
def test_tool_form_and_export_redact_only_scoped_tools(bindings, scope):
    session, write, _ = bindings
    session.scalar.return_value = official_skill() if scope != "unrelated" else None
    session.get.return_value = search_tool() if scope == "official" else None
    values = {"tavily_api_key": "secret", "max_results": 0}
    if scope == "unrelated":
        assert shared_tool.save_scoped_tool(ToolInstanceInfoRequest(agent_id=42, tool_id=7, enabled=True, params={}), "tenant", "editor") is None
        write.assert_not_called()
    expected = {"unrelated": None, "stale": ({}, []), "official": ({"max_results": 0}, ["tavily_api_key"])}
    assert shared_tool.project_tool_config(7, "tenant", values) == expected[scope]
    external = SimpleNamespace(name="tavily_search", source="mcp", params=values, metadata={"id": 1})
    local = SimpleNamespace(name="tavily_search", source="local", params=values, metadata={"api_key": "secret"})
    shared_tool.redact_exported_tools("tenant", [external])
    session.scalars.return_value = rows(search_tool())
    shared_tool.redact_exported_tools("tenant", [local, external])
    assert local.params == {"max_results": 0}
    assert local.metadata == {}
    assert external.params == values


@pytest.mark.parametrize("scenario", ["ok", "disabled", "missing", "duplicate", "unverified", "email", "legacy_email", "stale_email"])
def test_publication_validates_current_tool_binding(bindings, scenario):
    session, *_ = bindings
    email = scenario in {"email", "legacy_email", "stale_email"}
    skill = official_skill("email-utils" if email else "search-web-tavily")
    selected = [7] if scenario == "email" else []
    instance = {"skill_id": 71, "enabled": True, "uses_shared_tool_config": scenario != "legacy_email",
                "selected_tool_ids": selected}
    email_tool = ToolInfo(tool_id=7, name="get_email", params=[])
    values = {"imap_server": "mail.example", "imap_port": 993, "username": "test", "password": "secret"}
    email_tool.params = [{"name": name, "type": "integer" if name == "imap_port" else "string"} for name in values]
    session.scalar.return_value = email_tool if email else search_tool()
    linked = ToolInstance(enabled=True, params=values if email else {"tavily_api_key": "secret"})
    verified = [] if scenario == "unverified" else [skill]
    links = [] if scenario == "missing" else [linked]
    session.scalars.side_effect = [rows(*verified), rows(7), rows(*links)]
    shared_tool.shared_write_enabled.return_value = scenario != "disabled"
    instances = [instance, instance] if scenario == "duplicate" else [instance]
    if scenario == "duplicate":
        session.scalars.side_effect = [rows(skill), rows(7), rows(linked)]
    errors = {
        "disabled": "official_skill_rollout_disabled", "missing": "official_skill_requires_tool",
        "duplicate": "duplicate_resource_binding", "unverified": "official_skill_dependency_unavailable",
        "stale_email": "official_skill_dependency_unavailable",
    }
    shared_tool.validate_publication(session, "tenant", 42, [])
    if scenario in errors:
        with pytest.raises(ResourceBindingError, match=errors[scenario]):
            shared_tool.validate_publication(session, "tenant", 42, instances)
    else:
        assert shared_tool.validate_publication(session, "tenant", 42, instances) is None
    if scenario in {"ok", "email"}:
        shared_tool.require_tool_allowed.assert_called_with(
            "tenant", "get_email" if email else "tavily_search", 7, session=session,
        )


@pytest.mark.parametrize("enabled", [True, False])
def test_bulk_tool_selection_applies_scope_and_preserves_required_options(bindings, enabled):
    session, write_tool, write_skill = bindings
    session.scalar.side_effect = [official_skill(), search_tool(), search_tool()]
    current = SkillInstance(skill_id=71, enabled=True, uses_shared_tool_config=True)
    linked = ToolInstance(params={"tavily_api_key": "old"})
    active = [] if enabled else ["search-web-tavily"]
    session.scalars.side_effect = [
        *([rows(7)] if enabled else []),
        rows(current), rows(71), rows(7), rows(7), rows(7),
        rows(linked), rows(*active),
    ]
    selected = [7] if enabled else []
    patch = {7: {"tavily_api_key": "fixture"}} if enabled else {}
    assert shared_tool.apply_bulk_shared_bindings(42, "tenant", "editor", None, None, selected, patch) == ({71}, {7})
    assert write_tool.call_args.args[0].enabled is True
    assert write_tool.call_args.args[0].params == {"tavily_api_key": "fixture" if enabled else "old"}
    assert write_tool.call_args.kwargs["is_skill_dependency_only"] is not enabled
    write_skill.assert_not_called()


def test_bulk_tool_options_cannot_target_unselected_or_unrelated_tools(bindings):
    session, write_tool, _ = bindings
    assert shared_tool.apply_bulk_shared_bindings(42, "tenant", "editor", None, None, None) == (set(), set())
    with pytest.raises(ValidationError, match="selected Tool"):
        shared_tool.apply_bulk_shared_bindings(42, "tenant", "editor", None, None, [], {7: {}})
    session.scalars.return_value = rows()
    with pytest.raises(ValidationError, match="shared Tool"):
        shared_tool.apply_bulk_shared_bindings(42, "tenant", "editor", None, None, [7], {7: {}})
    assert shared_tool.shared_catalog_tool_ids("tenant", []) == set()
    session.scalars.return_value = rows(7)
    assert shared_tool.shared_catalog_tool_ids("tenant", [7, 9]) == {7}
    write_tool.assert_not_called()


@pytest.mark.parametrize("name,values,error", [
    ("knowledge_base_search", {"index_names": ["allowed"]}, None),
    ("knowledge_base_search", {"index_names": ["blocked"]}, ResourceBindingError),
    ("analyze_image", {"selected_model_id": "a"}, ValidationError),
    ("analyze_text_file", {"selected_model_id": "a"}, None),
])
def test_shared_options_check_referenced_resources(mocker, name, values, error):
    mocker.patch("infrastructure.agent_knowledge_scope.filter_accessible_local_indices", return_value=["allowed"])
    mocker.patch("infrastructure.rdb.model_records.get_model_by_model_id", return_value={"model_type": "llm"})
    if error:
        with pytest.raises(error):
            shared_tool._validate_tool_references({"name": name}, values, values, "tenant", "editor")
    else:
        assert shared_tool._validate_tool_references({"name": name}, values, values, "tenant", "editor") is None


def test_bulk_email_selection_keeps_per_operation_fields(bindings):
    session, write_tool, write_skill = bindings
    send = ToolInfo(tool_id=8, name="send_email", params=[
        {"name": name, "type": "string", "optional": False} for name in ("smtp_server", "username", "password")
    ])
    email = official_skill("email-utils")
    session.scalar.side_effect = [email, email, send]
    session.scalars.side_effect = [rows(), rows(71), rows(), rows(8), rows(), rows()]
    fields = {"email_send_enabled": True, "email_send__smtp_server": "mail.example",
              "email_send__username": "test", "email_send__password": "secret"}
    request = SkillInstanceInfoRequest(agent_id=42, skill_id=71, config_values=fields)
    assert shared_tool.apply_bulk_shared_bindings(42, "tenant", "editor", [request], None, None) == ({71}, set())
    assert write_skill.call_args.args[0]["selected_tool_ids"] == [8]
    assert write_tool.call_args.args[0].params["smtp_server"] == "mail.example"


def test_dependency_missing_or_blocked_prevents_skill_publication(bindings):
    session, *_ = bindings
    session.scalars.return_value = rows()
    with pytest.raises(ResourceBindingError, match="official_skill_dependency_unavailable"):
        shared_tool.project_skill_config({"skill_id": 71, "config_source": "tool"}, "tenant")
    assert shared_tool.project_skill_config({"skill_id": 71, "config_source": "skill"}, "tenant") is None
    assert shared_tool.project_skill_config({"skill_id": 71, "config_source": "tool"}, "tenant", version_no=1) is None
    session.scalars.return_value = rows(official_skill())
    shared_tool.validate_publication(session, "tenant", 42, [{"skill_id": 72, "enabled": True}])
    shared_tool.require_skill_allowed.assert_not_called()
