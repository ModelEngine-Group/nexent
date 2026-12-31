# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit regression for complete-resource Skill precedence and snapshot safety.

A skill mounted from the caller's tenant needs a grant for the caller; a
default skill the platform published needs none. The grant resolver is the
real one and reads an in-memory grant table.
"""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import permission.authorization.rbac as rbac
from agentos.protocol import EvaluationSkillTool
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.errors.exceptions import WorkbenchError
from agentos.identity import ServicePrincipal
from permission.authorization.tool_access import ToolDenylist
from management.services.agent import workbench
from management.services.skill import permission as skill_policy
from permission.authorization.grants import GrantAction
from test.common.skill_grants import SkillGrants
from runtime.agentos.prepared import skills as prepared_skills


DEFAULT_NAMES = ("pdf", "docx", "xlsx", "pptx", "canvas-design", "analyze-image")


@pytest.fixture(autouse=True)
def grants(mocker, monkeypatch):
    """Serve full scope from an in-memory catalog and grants from memory; the real lookups run."""
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    return SkillGrants(mocker, full_scope_roles=None)


@pytest.fixture
def catalog(monkeypatch, mocker, grants):
    rows = {
        1: {"skill_id": 1, "name": "analyze-image", "tool_ids": [10], "tenant_id": "tenant", "created_by": "owner",
            "config_schemas": [{"name": "region", "type": "string"}], "config_values": {"region": "default"}},
        2: {"skill_id": 2, "name": "analyze-image", "tool_ids": [20], "tenant_id": "tenant", "created_by": "owner",
            "config_schemas": [{"name": "region", "type": "string"}], "config_values": {"region": "tenant"}},
    }
    capture = Mock(side_effect=lambda name, owner: (("SKILL.md", owner.encode()),))
    definitions = {
        value: {"tool_id": value, "name": "analyze_image", "class_name": "AnalyzeImageTool",
                "author": ASSET_OWNER_TENANT_ID if value == 10 else "tenant", "is_available": True,
                "params": [{"name": "region", "default": "tool-default"}]}
        for value in (10, 20)
    }
    tools = Mock(side_effect=lambda ids: [deepcopy(definitions[i]) for i in ids])
    monkeypatch.setattr(workbench.skill_db, "get_skill_by_id", lambda skill_id, owner: deepcopy(rows.get(skill_id)))
    monkeypatch.setattr(workbench, "_capture_skill_file_snapshot", capture)
    monkeypatch.setattr(workbench, "query_tools_by_ids", tools)
    # The mount check resolves the caller's role in the tenant that owns the mounted skills.
    mocker.patch.object(skill_policy, "get_user_role_by_tenant", return_value="USER")
    # The viewer holds a grant on the tenant skill it mounts explicitly.
    grants.grant(2, GrantAction.VIEW, tenant_id="tenant", user_id="viewer")
    return rows, capture, definitions, tools


def resolve(mounts=(), defaults=({"skill_id": 1},), **kwargs):
    return workbench._resolve_skill_mounts(
        mounts, "tenant", defaults, user_id="viewer", published_tenant_id=ASSET_OWNER_TENANT_ID, **kwargs,
    )


@pytest.mark.parametrize("name", DEFAULT_NAMES)
def test_explicit_skill_replaces_same_name_default_as_one_resource(catalog, name):
    rows, capture, definitions, tools = catalog
    rows[1]["name"] = rows[2]["name"] = name
    rows[1]["config_schemas"].append({"name": "platform_only", "type": "string", "required": True})
    rows[1]["config_values"]["platform_only"] = "must-not-leak"
    definitions[10]["is_available"] = False
    before = deepcopy(rows)

    result = resolve(({"skill_id": 2, "config_values": {"region": "chosen"}},))

    assert [(s.skill_id, s.name, s.tool_ids, s.config_values) for s in result] == [(2, name, (20,), {"region": "chosen"})]
    assert result[0].files == (("SKILL.md", b"tenant"),)
    assert [t["tool_id"] for t in result[0].tool_definitions] == [20]
    capture.assert_called_once_with(name, "tenant")
    tools.assert_called_once_with([20])
    assert rows == before


def test_removing_explicit_mount_restores_published_configuration(catalog):
    result = resolve(defaults=({"skill_id": 1, "config_values": {"region": "published"}},))
    assert [(s.skill_id, s.tool_ids, s.config_values) for s in result] == [(1, (10,), {"region": "published"})]


def test_same_identity_preserves_existing_configuration_precedence(catalog):
    result = resolve(({"skill_id": 1, "config_values": {"region": "runtime"}},),
                     ({"skill_id": 1, "config_values": {"region": "published"}}, {"skill_id": 1}))
    assert len(result) == 1 and result[0].config_values == {"region": "runtime"}


@pytest.mark.parametrize("explicit", [True, False])
def test_same_priority_same_name_is_rejected_before_capture(catalog, grants, explicit):
    # Both same-priority skills are mounted, so the viewer holds a grant on each.
    grants.grant(1, GrantAction.VIEW, tenant_id="tenant", user_id="viewer")
    _, capture, _, tools = catalog
    with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_NAME_CONFLICT"):
        resolve(({"skill_id": 1}, {"skill_id": 2}) if explicit else (),
                () if explicit else ({"skill_id": 1}, {"skill_id": 2}))
    capture.assert_not_called()
    tools.assert_not_called()


def test_unauthorized_override_cannot_fall_back_to_default(catalog, grants):
    """Once the viewer's grant is revoked the mounted skill is refused; the default is not used instead."""
    assert [s.skill_id for s in resolve(({"skill_id": 2},))] == [2]
    catalog[1].reset_mock()
    catalog[3].reset_mock()
    grants.revoke(2, tenant_id="tenant")
    with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_FORBIDDEN"):
        resolve(({"skill_id": 2},))
    catalog[1].assert_not_called()
    catalog[3].assert_not_called()


class TestMountAccess:
    """Access to a mounted skill comes from the grant table; the group columns grant nothing."""

    def test_a_platform_default_needs_no_grant(self, catalog, grants):
        assert [s.skill_id for s in resolve()] == [1]
        grants.list_for_resources.assert_not_called()
        grants.groups_of_user.assert_not_called()

    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_any_grant_authorizes_a_tenant_mount(self, catalog, grants, grant):
        grants.revoke(2, tenant_id="tenant")
        grants.grant(2, grant, tenant_id="tenant", user_id="viewer")

        assert [s.skill_id for s in resolve(({"skill_id": 2},))] == [2]

    def test_a_tenant_mount_without_a_grant_is_refused_before_any_file_is_read(self, catalog, grants):
        grants.revoke(2, tenant_id="tenant")

        with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_FORBIDDEN") as refused:
            resolve(({"skill_id": 2},))
        assert refused.value.status_code == 403
        catalog[1].assert_not_called()
        catalog[3].assert_not_called()

    def test_the_legacy_group_columns_do_not_authorize_a_mount(self, catalog, grants):
        grants.revoke(2, tenant_id="tenant")
        catalog[0][2].update(group_ids="7", ingroup_permission="EDIT")
        grants.join("viewer", 7, tenant_id="tenant")

        with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_FORBIDDEN"):
            resolve(({"skill_id": 2},))

    def test_a_grant_kept_in_another_tenant_does_not_authorize_the_mount(self, catalog, grants):
        grants.revoke(2, tenant_id="tenant")
        grants.grant(2, GrantAction.EDIT, tenant_id="other", user_id="viewer")

        with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_FORBIDDEN"):
            resolve(({"skill_id": 2},))

    def test_the_creator_of_a_tenant_skill_mounts_it_without_a_grant(self, catalog, grants):
        grants.revoke(2, tenant_id="tenant")
        catalog[0][2]["created_by"] = "viewer"

        assert [s.skill_id for s in resolve(({"skill_id": 2},))] == [2]
        grants.list_for_resources.assert_not_called()

    def test_a_default_published_from_the_callers_own_tenant_needs_a_grant(self, catalog, grants):
        grants.revoke(2, tenant_id="tenant")
        published = ({"skill_id": 2, "config_values": {"region": "published"}},)

        with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_FORBIDDEN"):
            workbench._resolve_skill_mounts(
                (), "tenant", published, user_id="viewer", published_tenant_id="tenant",
            )
        grants.grant(2, GrantAction.VIEW, tenant_id="tenant", user_id="viewer")
        result = workbench._resolve_skill_mounts(
            (), "tenant", published, user_id="viewer", published_tenant_id="tenant",
        )
        assert [(s.skill_id, s.config_values) for s in result] == [(2, {"region": "published"})]

    def test_the_grant_is_read_once_for_every_mounted_skill_of_the_tenant(self, catalog, grants):
        catalog[0][3] = {**catalog[0][2], "skill_id": 3, "name": "other", "tool_ids": [20]}
        grants.grant(3, GrantAction.EDIT, tenant_id="tenant", user_id="viewer")

        assert [s.skill_id for s in resolve(({"skill_id": 2}, {"skill_id": 3}))] == [2, 3]

        reads = grants.list_for_resources.call_args_list
        assert [(read.kwargs["tenant_id"], read.kwargs["resource_ids"]) for read in reads] == [("tenant", ["2", "3"])]
        assert grants.groups_of_user.call_count == 1
        assert grants.groups_of_user.call_args.kwargs == {"tenant_id": "tenant", "user_id": "viewer"}

    def test_a_trusted_call_without_a_user_id_skips_the_grant_check(self, catalog, grants):
        grants.revoke(2, tenant_id="tenant")

        result = workbench._resolve_skill_mounts(
            ({"skill_id": 2},), "tenant", (), user_id=None, published_tenant_id=ASSET_OWNER_TENANT_ID,
        )

        assert [s.skill_id for s in result] == [2]
        grants.list_for_resources.assert_not_called()

    def test_a_failed_grant_lookup_is_not_turned_into_access(self, catalog, grants):
        grants.list_for_resources.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            resolve(({"skill_id": 2},))
        catalog[1].assert_not_called()


def test_unavailable_effective_dependency_is_rejected(catalog):
    catalog[2][20]["is_available"] = False
    with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE"):
        resolve(({"skill_id": 2},))


def test_missing_explicit_resource_cannot_fall_back_to_default(catalog):
    with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_FORBIDDEN"):
        resolve(({"skill_id": 999},))
    catalog[1].assert_not_called()


def test_empty_effective_skill_set_does_not_touch_storage(catalog):
    assert resolve((), ()) == ()
    catalog[1].assert_not_called()
    catalog[3].assert_not_called()


def test_different_skills_cannot_introduce_same_name_tools_with_different_ids(catalog):
    catalog[0][2]["name"] = "other-skill"
    with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_TOOL_CONFLICT"):
        resolve(({"skill_id": 2},))


def test_different_skills_can_share_the_same_tool_identity(catalog):
    catalog[0][2].update(name="other-skill", tool_ids=[10], config_values={"region": "default"})
    result = resolve(({"skill_id": 2},))
    assert [s.skill_id for s in result] == [1, 2]
    catalog[3].assert_called_once_with([10])


@pytest.mark.parametrize("blocked", [None, "source", "skill", "tool"])
def test_shared_workbench_mount_requires_an_allowed_local_tool_and_hides_legacy_config(catalog, mocker, blocked):
    skills, capture, definitions, _ = catalog
    skills[1]["config_source"] = "tool"
    definitions[10]["source"] = "mcp" if blocked == "source" else "local"
    refs = {f"{blocked}:{1 if blocked == 'skill' else 10}"} if blocked in {"skill", "tool"} else set()
    policy = ToolDenylist(frozenset(), frozenset(refs))
    mocker.patch.object(workbench, "load_tool_denylist", return_value=policy)
    capture.side_effect = None
    capture.return_value = (("SKILL.md", b"guide"), ("config/config.yaml", b"api_key: obsolete"))
    default = {"skill_id": 1, "config_values": {"region": "legacy"}, "uses_shared_tool_config": True}

    if blocked:
        with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE"):
            resolve(defaults=(default,))
    else:
        result, = resolve(defaults=(default,))
        assert result.config_values == {}
        assert result.shared_tool == {"tool_id": 10, "overrides": {}, "requires_binding": True}
        assert dict(result.files) == {"SKILL.md": b"guide", "config/config.yaml": b"{}\n"}


def test_snapshot_duplicate_names_fail_before_any_file_write(tmp_path, mocker):
    rows = {
        skill_id: {"name": "same", "description": str(skill_id), "config": {}}
        for skill_id in (1, 2)
    }
    before = deepcopy(rows)
    resource = SimpleNamespace(
        agent_id=7, version_no=2, origin="SYSTEM", evaluation_options=None, skill_refs=[],
        workbench_skill_refs=[SimpleNamespace(skill_id=key) for key in rows],
        tools=[SimpleNamespace(tool_id=tool) for tool in EvaluationSkillTool],
    )
    mocker.patch.object(prepared_skills, "fetch_workbench_skill_mounts", return_value={})
    mocker.patch.object(prepared_skills, "read_workbench_skill_rows", return_value=rows)
    stage = mocker.patch.object(prepared_skills, "skill_stage_path", return_value=tmp_path)
    capture = mocker.patch.object(prepared_skills, "capture_skill_files")

    with pytest.raises(ValueError, match="Duplicate evaluation skill name"):
        prepared_skills.materialize_skill_tools(
            resource, ServicePrincipal("viewer", "tenant"), str(tmp_path), debug_run_id="a" * 32,
        )
    stage.assert_not_called()
    capture.assert_not_called()
    assert list(tmp_path.iterdir()) == []
    assert rows == before


@pytest.mark.parametrize("receive,send,allowed", [
    (True, False, (20,)), (False, True, (21,)), (True, True, (20, 21)),
])
def test_management_email_mount_checks_selected_tool_policy(catalog, monkeypatch, receive, send, allowed):
    from permission.authorization.tool_access import ToolDenylist

    rows, _, definitions, _ = catalog
    rows[2].update(name="email-utils", source="official",
                   config_source="tool", tool_ids=[20, 21])
    for tool_id, name in [(20, "get_email"), (21, "send_email")]:
        definitions[tool_id] = dict(tool_id=tool_id, source="local", name=name, author="tenant", is_available=True)
    mounts = ({"skill_id": 2, "config_values": {"email_receive_enabled": receive, "email_send_enabled": send}},)
    monkeypatch.setattr(workbench, "load_tool_denylist", lambda _: ToolDenylist(frozenset(), frozenset()))
    mounted, = resolve(mounts, defaults=())
    assert mounted.tool_ids == allowed and mounted.config_values == {}
    assert set(mounted.shared_tool["operations"]) == {str(i) for i in allowed}
    monkeypatch.setattr(workbench, "load_tool_denylist",
                        lambda _: ToolDenylist(frozenset(), frozenset({f"tool:{allowed[-1]}"})))
    with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE"):
        resolve(mounts, defaults=())


def test_verified_renamed_install_replaces_legacy_official_default(catalog, monkeypatch):
    from permission.authorization.tool_access import ToolDenylist

    rows, capture, definitions, _ = catalog
    rows[1]["source"] = "official"
    rows[2].update(name="analyze-image", source="official", config_source="tool")
    definitions[20]["source"] = "local"
    monkeypatch.setattr(workbench, "load_tool_denylist", lambda _: ToolDenylist(frozenset(), frozenset()))
    chosen, = resolve(({"skill_id": 2},))
    assert (chosen.name, chosen.tool_ids) == ("analyze-image", (20,))
    capture.assert_called_once_with("analyze-image", "tenant")
    default, = resolve()
    assert (default.name, default.tool_ids) == ("analyze-image", (10,))
    rows[2]["name"] = "analyze-image_1"
    with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_TOOL_CONFLICT"):
        resolve(({"skill_id": 2},))
