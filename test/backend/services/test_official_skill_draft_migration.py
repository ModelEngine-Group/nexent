# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import SQLAlchemyError

from management.services.skill import draft_migration as migration

TOOL = {
    "name": "tavily_search",
    "params": [
        {"name": "tavily_api_key", "type": "string", "optional": False},
        {"name": "max_results", "type": "integer", "default": 5, "constraints": {"ge": 0}},
        {"name": "image_filter", "type": "boolean", "default": True},
    ],
}


@pytest.mark.parametrize(
    ("explicit", "legacy", "expected", "conflicts"),
    [
        (None, {"tavily_api_key": "legacy", "max_results": 0, "image_filter": False},
         {"tavily_api_key": "legacy", "max_results": 0, "image_filter": False}, []),
        ({}, {"tavily_api_key": "legacy", "max_results": 9, "image_filter": False},
         {"tavily_api_key": "legacy"}, ["image_filter", "max_results"]),
        ({"tavily_api_key": "explicit", "image_filter": False, "max_results": 0},
         {"tavily_api_key": "legacy", "max_results": 8, "image_filter": False},
         {"tavily_api_key": "explicit", "image_filter": False, "max_results": 0}, ["max_results", "tavily_api_key"]),
        ({"tavily_api_key": "********", "max_results": -1}, {"tavily_api_key": "legacy"},
         {"tavily_api_key": "legacy"}, []),
        ({"tavily_api_key": "explicit", "max_results": 5}, {"tavily_api_key": "explicit", "max_results": 5},
         {"tavily_api_key": "explicit", "max_results": 5}, []),
    ],
)
def test_valid_explicit_and_default_values_take_precedence(explicit, legacy, expected, conflicts):
    from management.services.skill.draft_migration import choose_tool_values

    values, conflicting_fields, unresolved_fields = choose_tool_values(TOOL, explicit, legacy)
    assert values == expected
    assert conflicting_fields == conflicts
    assert unresolved_fields == []


def test_unresolved_values_only_name_the_fields():
    from management.services.skill.draft_migration import choose_tool_values

    values, conflicts, unresolved = choose_tool_values(TOOL, None, {
        "tavily_api_key": "********", "exclude_domains": ["legacy.example"],
    })
    assert values == {}
    assert conflicts == []
    assert unresolved == ["tavily_api_key"]


@pytest.fixture
def draft(mocker):
    session = mocker.Mock()
    session.execute.return_value.all.return_value = [(42, 71)]
    mocker.patch.object(migration, "get_db_session", side_effect=lambda: nullcontext(session))
    declaration = {"declared_tool_name": TOOL["name"]}
    mocker.patch.object(migration, "read_official_declaration", return_value=declaration)
    mocker.patch.object(migration, "require_skill_allowed")
    mocker.patch.object(migration, "require_tool_allowed")
    mocker.patch.object(migration.shared_tool, "_dependency", return_value={**TOOL, "tool_id": 7})
    mocker.patch.object(migration.shared_tool, "shared_write_enabled", return_value=True)
    agent = SimpleNamespace(agent_origin="USER", created_by="owner")
    skill = SimpleNamespace(
        skill_id=71, skill_name="search-web-tavily", config_values={"tavily_api_key": "legacy"},
        official_package={"name": "search-web-tavily", "sha256": "a" * 64},
    )
    instance = SimpleNamespace(
        enabled=True, uses_shared_tool_config=False, user_id="editor",
        config_values={"max_results": 0, "skill_only": "keep"},
    )
    session.scalar.side_effect = [agent, skill]
    session.scalars.return_value = [7]
    mocker.patch.object(migration, "lock_agent_versions", return_value=[agent])
    mocker.patch.object(migration.shared_tool, "_single_instance", return_value=instance)
    mocker.patch.object(migration.shared_tool, "_tool_instance", return_value=None)
    mocker.patch.object(migration, "read_tool_skill_pairs", return_value=[(instance, {"tool_ids": [7]})])
    write = mocker.patch.object(migration, "create_or_update_tool_by_tool_info")
    return session, agent, skill, instance, write


def run_migration(*, apply=False, rollback=False):
    return migration.run_draft_migration(
        "tenant", package="search-web-tavily", archive_dir="fixture-archives",
        apply=apply, rollback=rollback, actor="auditor" if apply else None,
    )


@pytest.mark.parametrize("mode", ["preview", "apply"])
def test_migrate_draft_moves_constructor_options_only_on_apply(draft, mode):
    session, _, skill, instance, write = draft
    apply = mode == "apply"
    if apply:
        session.scalar.side_effect = [skill]
    result = run_migration(apply=apply)
    assert result == {
        "tenant_id": "tenant", "mode": "migrate", "dry_run": not apply,
        "rows": [{"agent_id": 42, "skill_id": 71,
                  "status": "migrated" if apply else "would_migrate", "conflict_fields": []}],
    }
    assert instance.uses_shared_tool_config is apply
    assert instance.config_values == ({"skill_only": "keep"} if apply else {"max_results": 0, "skill_only": "keep"})
    assert "legacy" not in str(result)
    if apply:
        assert instance.updated_by == "auditor"
        assert write.call_args.args[0].model_dump() == {
            "tool_id": 7, "agent_id": 42, "enabled": True, "version_no": 0,
            "params": {"tavily_api_key": "legacy", "max_results": 0},
        }
        assert write.call_args.kwargs["db_session"] is session
    else:
        write.assert_not_called()
        migration.lock_agent_versions.assert_not_called()


@pytest.mark.parametrize("apply", [False, True])
def test_rollback_keeps_skill_fields_and_does_not_copy_tool_secrets(draft, apply):
    session, _, skill, instance, write = draft
    instance.uses_shared_tool_config = True
    saved = {"tavily_api_key": "secret", "max_results": 8}
    migration.shared_tool._tool_instance.return_value = SimpleNamespace(enabled=True, params=saved)
    if apply:
        session.scalar.side_effect = [skill]
    result = run_migration(apply=apply, rollback=True)
    assert result["mode"] == "rollback"
    assert result["rows"][0]["status"] == ("restored" if apply else "would_restore")
    assert instance.config_values == ({"max_results": 8, "image_filter": True, "skill_only": "keep"} if apply else
                                      {"max_results": 0, "skill_only": "keep"})
    assert instance.uses_shared_tool_config is not apply
    assert saved["tavily_api_key"] == "secret"
    write.assert_not_called()


@pytest.mark.parametrize("state,expected", [
    ("disabled_skill", {"status": "skill_disabled"}),
    ("already_shared", {"status": "already_shared"}),
    ("already_compatible", {"status": "already_compatible"}),
    ("origin", {"status": "blocked", "reason": "tenant_agent_draft_unavailable"}),
    ("removed", {"status": "blocked", "reason": "skill_binding_unavailable"}),
    ("unverified", {"status": "blocked", "reason": "unverified_official_skill"}),
    ("wrong_package", {"status": "blocked", "reason": "official_package_unavailable"}),
    ("ambiguous_catalog", {"status": "blocked", "reason": "official_skill_dependency_unavailable"}),
    ("shared_missing_tool", {"status": "blocked", "reason": "official_skill_requires_tool"}),
    ("shared_invalid_tool", {"status": "blocked", "reason": "tool_validation_failed"}),
    ("rollout_disabled", {"status": "blocked", "reason": "official_skill_rollout_disabled"}),
    ("ambiguous_implicit", {"status": "blocked", "reason": "ambiguous_implicit_tool_binding"}),
    ("missing_required", {"status": "blocked", "reason": "invalid_or_missing_tool_fields",
                         "fields": ["tavily_api_key"], "conflict_fields": []}),
    ("invalid_config", {"status": "blocked", "reason": "invalid_configuration_object"}),
    ("database_error", {"status": "blocked", "reason": "database_error"}),
])
def test_draft_migration_reports_unsafe_or_unchanged_states_without_writing(draft, state, expected):
    session, agent, skill, instance, write = draft
    if state == "disabled_skill":
        instance.enabled = False
    elif state == "origin":
        agent.agent_origin = "SYSTEM"
    elif state == "removed":
        migration.shared_tool._single_instance.return_value = None
    elif state == "unverified":
        skill.official_package["sha256"] = "invalid"
    elif state == "wrong_package":
        skill.official_package["name"] = "other"
    elif state == "ambiguous_catalog":
        session.scalars.return_value = [7, 8]
    elif state in {"shared_missing_tool", "shared_invalid_tool", "already_shared"}:
        instance.uses_shared_tool_config = True
        if state != "shared_missing_tool":
            saved = {"tavily_api_key": "fixture"} if state == "already_shared" else {}
            migration.shared_tool._tool_instance.return_value = SimpleNamespace(enabled=True, params=saved)
    elif state == "rollout_disabled":
        session.scalar.side_effect = [skill]
        migration.shared_tool.shared_write_enabled.return_value = False
    elif state == "ambiguous_implicit":
        migration.read_tool_skill_pairs.return_value *= 2
    elif state == "missing_required":
        skill.config_values = None
    elif state == "invalid_config":
        instance.config_values = ["unknown"]
    elif state == "database_error":
        migration.shared_tool._tool_instance.side_effect = SQLAlchemyError("database details")
    row, = run_migration(apply=state == "rollout_disabled", rollback=state == "already_compatible")["rows"]
    assert row == {"agent_id": 42, "skill_id": 71, **expected}
    write.assert_not_called()
    assert not hasattr(instance, "updated_by")


@pytest.mark.parametrize("tenant,options", [
    ("", {}),
    ("tenant", {"package": "unknown"}),
    ("tenant", {"apply": True}),
])
def test_write_requires_supported_scope_and_audit_actor(tenant, options):
    with pytest.raises(ValueError, match="tenant|audit actor"):
        migration.run_draft_migration(tenant, **options)
