# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit regressions for Workbench catalog scope and effective IDs.

Access to a skill mounted from the caller's tenant comes from the unified
grant table. The resolver behind it is the real one; only the grant table is
replaced by an in-memory copy.
"""

from types import SimpleNamespace
from contextlib import nullcontext

import pytest

import permission.authorization.rbac as rbac
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.errors.exceptions import WorkbenchError
from agentos.identity import ServicePrincipal
from infrastructure.official_skill_packages import OFFICIAL_SINGLE_TOOL_PACKAGES
from infrastructure.rdb import workbench_skill_records as records
from infrastructure.rdb.skill_execution_records import SkillInfo
from permission.authorization import grant_storage
from permission.authorization.grants import GrantAction
from test.common.skill_grants import SkillGrants

ACTOR = ServicePrincipal("member", "tenant")


def skill(skill_id, *, created_by="owner", source="custom", **columns):
    """A mapped skill row, as a query returns it; the reader converts it with ``as_dict``."""
    return SkillInfo(
        skill_id=skill_id, skill_name="report", skill_description="", config_schemas=[], config_values={},
        source=source, created_by=created_by, tenant_id=ACTOR.tenant_id, **columns,
    )


@pytest.fixture(autouse=True)
def grants(mocker, monkeypatch):
    """Serve full scope from an in-memory catalog and grants from memory; the real lookups run."""
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    return SkillGrants(mocker, full_scope_roles=None)


@pytest.fixture
def session(mocker):
    db = mocker.Mock()
    db.scalar.return_value = 1
    db.execute.side_effect = [[(1, {"format": "published"}, False, None)], [(1, 15), (1, 10)]]
    db.scalars.return_value = [skill(1)]
    mocker.patch.object(records, "get_db_session", return_value=nullcontext(db))
    mocker.patch.object(records, "tenant_membership_matches", return_value=True)
    mocker.patch.object(records, "get_user_role_by_tenant", return_value=("USER",))
    return db


def test_published_default_uses_platform_scope_and_skips_tenant_acl(session, grants):
    rows = records.read_workbench_skill_rows(7, 3, ACTOR, {}, {1})
    assert rows[1]["owner_tenant_id"] == ASSET_OWNER_TENANT_ID
    assert rows[1]["config"] == {"format": "published"}
    assert rows[1]["tool_ids"] == [10, 15]
    assert session.scalar.call_count == 1
    assert session.scalar.call_args.args[1] == {
        "agent_id": 7, "version_no": 3, "owner": ASSET_OWNER_TENANT_ID,
    }
    assert (1, ASSET_OWNER_TENANT_ID) in next(iter(session.scalars.call_args.args[0].compile().params.values()))
    # A default skill the platform published needs no grant, so no grant is read.
    grants.list_for_resources.assert_not_called()
    grants.groups_of_user.assert_not_called()


def test_no_published_workbench_identity_stops_before_catalog_read(session):
    session.scalar.return_value = None
    assert records.read_workbench_skill_rows(7, 3, ACTOR, {}, {1}) == {}
    session.execute.assert_not_called()
    session.scalars.assert_not_called()


def test_invalid_membership_stops_before_platform_lookup(session, mocker):
    mocker.patch.object(records, "tenant_membership_matches", return_value=False)
    assert records.read_workbench_skill_rows(7, 3, ACTOR, {}, {1}) == {}
    session.scalar.assert_not_called()


@pytest.mark.parametrize(("explicit_owner", "expected_ids", "result_ids"), [
    ("member", {2}, {2}),
    ("member", {1, 2}, set()),
    ("member", {1}, set()),
    ("other-user", {2}, set()),
])
def test_signed_ids_must_match_the_authorized_winner(session, explicit_owner, expected_ids, result_ids):
    session.execute.side_effect = [[(1, {"format": "published"}, False, None)], [(2, 20)]]
    session.scalars.return_value = [skill(1), skill(2, created_by=explicit_owner)]
    rows = records.read_workbench_skill_rows(7, 3, ACTOR, {2: {}}, expected_ids)
    assert rows.keys() == result_ids
    if result_ids:
        assert rows[2]["owner_tenant_id"] == ACTOR.tenant_id
        assert rows[2]["config"] == {}
        assert rows[2]["tool_ids"] == [20]
    else:
        assert session.execute.call_count == 1


def test_absent_tenant_mount_cannot_fall_back_to_platform_default(session):
    assert records.read_workbench_skill_rows(7, 3, ACTOR, {2: {}}, {1}) == {}
    assert session.execute.call_count == 1


class TestTenantMountAccess:
    """A skill mounted from the caller's tenant needs a grant for the caller."""

    def mount(self, session, **columns):
        session.execute.side_effect = [[(1, {"format": "published"}, False, None)], [(2, 20)]]
        session.scalars.return_value = [skill(1), skill(2, **columns)]
        return records.read_workbench_skill_rows(7, 3, ACTOR, {2: {}}, {2})

    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_any_grant_on_the_mounted_skill_authorizes_the_mount(self, session, grants, grant):
        grants.grant(2, grant, tenant_id="tenant", user_id="member")

        assert self.mount(session).keys() == {2}

    def test_a_mount_without_a_grant_is_refused(self, session, grants):
        assert self.mount(session) == {}

    def test_the_legacy_group_columns_do_not_authorize_a_mount(self, session, grants):
        grants.join("member", 7, tenant_id="tenant")

        assert self.mount(session, group_ids="7", ingroup_permission="EDIT") == {}

    def test_a_grant_kept_in_another_tenant_does_not_authorize_the_mount(self, session, grants):
        grants.grant(2, GrantAction.EDIT, tenant_id="other", user_id="member")

        assert self.mount(session) == {}

    def test_a_revoked_grant_removes_access_to_the_mount(self, session, grants):
        grants.grant(2, GrantAction.EDIT, tenant_id="tenant", user_id="member")
        assert self.mount(session).keys() == {2}

        grants.revoke(2, tenant_id="tenant")
        assert self.mount(session) == {}

    def test_the_memberships_are_read_for_the_caller_in_the_callers_tenant(self, session, grants):
        grants.grant(2, GrantAction.VIEW, tenant_id="tenant", user_id="member")

        self.mount(session)

        reads = grant_storage.list_for_resources.call_args_list
        assert [(read.kwargs["tenant_id"], read.kwargs["resource_ids"]) for read in reads] == [("tenant", ["2"])]
        assert grant_storage.groups_of_user.call_args.kwargs == {"tenant_id": "tenant", "user_id": "member"}

    def test_a_failed_grant_lookup_is_not_turned_into_access(self, session, grants):
        grants.list_for_resources.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            self.mount(session)
@pytest.mark.parametrize("package", sorted(OFFICIAL_SINGLE_TOOL_PACKAGES))
@pytest.mark.parametrize("denied", ["tenant", "skill", "tool", None])
def test_tenant_official_mount_needs_an_available_authorized_dependency(session, mocker, denied, package):
    from permission.authorization.tool_access import ToolDenylist

    from infrastructure.official_skill_packages import read_official_declaration
    from pathlib import Path

    directory = Path(__file__).resolve().parents[3] / "deploy/docker/assets/official-skills-zip"
    tool_name = read_official_declaration(directory, package)["declared_tool_name"]
    mounted = skill(2, source="official")
    mounted.skill_name = package
    mounted.config_values = {"tavily_api_key": "legacy-credential"}
    session.execute.side_effect = [[], [(2, 20)]]
    session.scalars.return_value = [mounted]
    session.get.return_value = SimpleNamespace(
        name=tool_name, source="local", is_available=True, delete_flag="N",
        author="other-tenant" if denied == "tenant" else ACTOR.tenant_id,
    )
    blocked = {"skill": {"skill:2"}, "tool": {"tool:20"}}.get(denied, set())
    mocker.patch.object(records, "load_tool_denylist", return_value=ToolDenylist(frozenset(), frozenset(blocked)))
    mounts = {2: {}}
    if denied:
        with pytest.raises(WorkbenchError, match="RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE"):
            records.resolve_workbench_skill_rows(7, 3, ACTOR, mounts)
    else:
        rows = records.resolve_workbench_skill_rows(7, 3, ACTOR, mounts)
        assert rows[2]["config"] == {}
        assert rows[2]["shared_tool"] == {"tool_id": 20, "overrides": {}, "requires_binding": False}


@pytest.mark.parametrize("receive, send, expected", [
    (True, False, [20]), (False, True, [21]), (True, True, [20, 21]),
])
def test_email_mount_routes_only_selected_overrides(session, mocker, receive, send, expected):
    from tools.snapshot.bindings import merge_workbench_tool_records
    from permission.authorization.tool_access import ToolDenylist

    mounted = skill(2, source="official")
    mounted.skill_name = "email-utils"
    session.execute.side_effect = [[], [(2, 20), (2, 21)]]
    session.scalars.return_value = [mounted]
    definitions = {
        i: dict(tool_id=i, name=name, source="local", is_available=True, delete_flag="N", author="tenant",
                params=[{"name": field, "type": "integer" if field == "timeout" else "string", "default": default}
                        for field, default in [("timeout", 1), ("username", "test"), ("password", "dummy"),
                                               ("imap_server", "imap"), ("imap_port", "993"), ("smtp_server", "smtp")]])
        for i, name in [(20, "get_email"), (21, "send_email")]
    }
    session.get.side_effect = lambda _, i: SimpleNamespace(**definitions[i])
    mocker.patch.object(records, "load_tool_denylist", return_value=ToolDenylist(frozenset(), frozenset()))
    values = {"email_receive_enabled": receive, "email_send_enabled": send}
    if receive:
        values["email_receive__timeout"] = 10
    if send:
        values["email_send__timeout"] = 11
    row = records.resolve_workbench_skill_rows(7, 3, ACTOR, {2: values})[2]
    assert row["tool_ids"] == expected and row["config"] == {}
    row["tool_definitions"] = [definitions[i] for i in expected]
    tools = merge_workbench_tool_records([], [row])
    assert {tool["tool_id"]: tool["workbench_temporary_fields"] for tool in tools} == {
        i: {"timeout": i - 10} for i in expected
    }


def test_published_mail_uses_only_the_pinned_selection(session, mocker):
    from permission.authorization.tool_access import ToolDenylist

    installed = skill(1, source="official")
    installed.skill_name = "email-utils"
    session.scalars.return_value = [installed]
    session.execute.side_effect = [[(1, {}, True, [20])], [(1, 20), (1, 21)]]
    session.get.side_effect = lambda _, i: SimpleNamespace(
        name="get_email" if i == 20 else "send_email", author=ASSET_OWNER_TENANT_ID,
        source="local", is_available=True, delete_flag="N",
    )
    mocker.patch.object(records, "load_tool_denylist", return_value=ToolDenylist(frozenset(), frozenset({"tool:21"})))
    mounted = records.resolve_workbench_skill_rows(7, 3, ACTOR, {})[1]
    assert mounted["tool_ids"] == [20]
    assert mounted["shared_tool"]["requires_binding"] is True


def test_mail_mount_rejects_ambiguous_missing_or_inactive_dependencies():
    from permission.authorization.workbench_skills import workbench_email_mount

    receive = {"tool_id": 20, "name": "get_email"}
    with pytest.raises(WorkbenchError, match="DEPENDENCY_UNAVAILABLE"):
        workbench_email_mount([receive, receive], {"email_receive_enabled": True}, None, False)
    with pytest.raises(WorkbenchError, match="DEPENDENCY_UNAVAILABLE"):
        workbench_email_mount([receive], {}, [21], True)
    with pytest.raises(WorkbenchError, match="CONFIG_INVALID"):
        workbench_email_mount([receive], {"email_receive_enabled": False}, None, False)
