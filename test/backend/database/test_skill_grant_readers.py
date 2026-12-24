# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Readers outside the Skill routes that decide skill access on the grant table.

The Agent binding check, the Creator skill catalog, the Creator skill target
and the Workbench authorization call run the real resolver; the grant table is
an in-memory copy.
"""

from contextlib import nullcontext

import pytest
from sqlalchemy.dialects import postgresql

import permission.authorization.rbac as rbac
from contracts.errors.exceptions import ResourceBindingError, WorkbenchError
from infrastructure.rdb import creator_access
from infrastructure.rdb import nl2agent_binding_records as catalog_records
from infrastructure.rdb.skill_execution_records import SkillInfo
from management.services.agent import workbench
from management.services.skill import access as binding
from permission.authorization.grants import GrantAction
from test.common.skill_grants import SkillGrants

TENANT = "a"
NOT_VISIBLE = "resource_not_visible"
SKILL = {"skill_id": 7, "name": "shared", "tenant_id": TENANT, "created_by": "owner", "source": "custom"}
NOT_EDITABLE = "Skill target is not editable"


def mapped_row(skill_id=7, **columns):
    """A mapped skill row, as a query returns it; the readers convert it with ``as_dict``."""
    values = dict(
        skill_id=skill_id, skill_name="shared", skill_description="A shared skill", skill_content="# Shared",
        skill_tags=["reports"], config_schemas=[], config_values={}, source="custom", created_by="owner",
        tenant_id=TENANT, delete_flag="N",
    )
    return SkillInfo(**{**values, **columns})


@pytest.fixture(autouse=True)
def grants(mocker, monkeypatch):
    """Serve full scope from an in-memory catalog and grants from memory; the real lookups run."""
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    return SkillGrants(mocker, full_scope_roles=None)


class TestSkillBindingCheck:
    """Binding a skill to an Agent needs any grant for the caller; only the new bindings are checked."""

    # The summary rows of the caller's tenant. The first one still names a group in its legacy columns.
    ROWS = {
        7: dict(SKILL, group_ids=[7], ingroup_permission="EDIT"),
        8: dict(SKILL, skill_id=8, source="official"),
        9: dict(SKILL, skill_id=9),
    }

    @pytest.fixture(autouse=True)
    def summaries(self, mocker):
        """A skill of another tenant, a deleted one or one outside the request is absent from the read."""
        rows = self.ROWS
        lookup = mocker.patch.object(
            binding.skill_db,
            "list_skill_access_summaries",
            side_effect=lambda tenant_id, skill_ids: [dict(rows[number]) for number in skill_ids if number in rows],
        )
        mocker.patch.object(binding, "get_user_role_by_tenant", return_value="USER")
        return lookup

    def test_an_empty_selection_is_not_checked(self, summaries):
        binding.require_visible_skills(TENANT, None, [])

        summaries.assert_not_called()

    def test_a_binding_without_a_user_is_refused(self, summaries):
        with pytest.raises(ResourceBindingError) as refused:
            binding.require_visible_skills(TENANT, None, [7])

        assert refused.value.code == NOT_VISIBLE
        summaries.assert_not_called()

    @pytest.mark.parametrize("action", [GrantAction.VIEW, GrantAction.EDIT])
    def test_any_grant_allows_the_binding(self, grants, summaries, action):
        grants.grant(7, action, tenant_id=TENANT, user_id="editor")

        binding.require_visible_skills(TENANT, "editor", [7])

        # The summaries are read once, for the requested skills of the caller's tenant.
        summaries.assert_called_once_with(TENANT, [7])

    def test_a_revoked_grant_refuses_the_binding_again(self, grants):
        grants.grant(7, GrantAction.VIEW, tenant_id=TENANT, user_id="editor")
        binding.require_visible_skills(TENANT, "editor", [7])

        grants.revoke(7, tenant_id=TENANT)

        with pytest.raises(ResourceBindingError) as refused:
            binding.require_visible_skills(TENANT, "editor", [7])
        assert refused.value.code == NOT_VISIBLE

    def test_a_skill_without_a_grant_is_refused(self, grants):
        with pytest.raises(ResourceBindingError) as refused:
            binding.require_visible_skills(TENANT, "stranger", [7])

        assert refused.value.code == NOT_VISIBLE

    def test_one_unseen_skill_refuses_the_whole_selection(self, grants):
        grants.grant(7, GrantAction.VIEW, tenant_id=TENANT, user_id="editor")

        with pytest.raises(ResourceBindingError) as refused:
            binding.require_visible_skills(TENANT, "editor", [7, 9])
        assert refused.value.code == NOT_VISIBLE

    def test_a_skill_of_another_tenant_or_a_deleted_one_is_refused(self, grants):
        """The summary read covers the caller's tenant and rows that are not deleted, nothing else."""
        grants.grant(99, GrantAction.EDIT, tenant_id="other", user_id="editor")

        with pytest.raises(ResourceBindingError) as refused:
            binding.require_visible_skills(TENANT, "editor", [99])
        assert refused.value.code == NOT_VISIBLE

    def test_the_groups_of_the_legacy_columns_allow_no_binding(self, grants):
        grants.join("editor", 7, tenant_id=TENANT)

        with pytest.raises(ResourceBindingError) as refused:
            binding.require_visible_skills(TENANT, "editor", [7])
        assert refused.value.code == NOT_VISIBLE

    def test_the_creator_may_bind_their_own_skill(self, grants):
        binding.require_visible_skills(TENANT, "owner", [7])

        # The creator rule decides before any grant is read.
        grants.list_for_resources.assert_not_called()

    def test_an_official_skill_may_be_bound_without_a_grant(self, grants):
        binding.require_visible_skills(TENANT, "member", [8])

    def test_the_callers_role_is_read_in_the_tenant_of_the_request(self, grants, mocker):
        grants.grant(7, GrantAction.VIEW, tenant_id=TENANT, user_id="editor")
        lookup = mocker.patch.object(binding, "get_user_role_by_tenant", return_value="USER")

        binding.require_visible_skills(TENANT, "editor", [7])

        lookup.assert_called_once_with(user_id="editor", tenant_id=TENANT)
        reads = grants.list_for_resources.call_args_list
        assert [(read.kwargs["tenant_id"], read.kwargs["resource_ids"]) for read in reads] == [(TENANT, ["7"])]

    def test_a_failed_grant_lookup_fails_the_check(self, grants):
        grants.list_for_resources.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            binding.require_visible_skills(TENANT, "editor", [7])


class TestCreatorSkillCatalog:
    """The catalog a Creator may search or bind holds only skills the caller holds a grant for."""

    @pytest.fixture
    def session(self, mocker):
        session = mocker.Mock()
        session.scalars.return_value = [mapped_row(7), mapped_row(8), mapped_row(9, source="official")]
        return session

    def read(self, session, user_id="reader", **kwargs):
        return catalog_records._skill_catalog(session, TENANT, user_id, "USER", **kwargs)

    @staticmethod
    def listed(catalog):
        return [skill["skill_id"] for skill in catalog]

    def test_a_granted_skill_is_listed_with_its_fields(self, session, grants):
        grants.grant(7, GrantAction.VIEW, tenant_id=TENANT, user_id="reader")

        catalog = self.read(session)

        # The official skill stays readable without a grant; the custom one without a grant is left out.
        assert self.listed(catalog) == [7, 9]
        assert {key: catalog[0][key] for key in ("skill_id", "name", "description", "tags", "content")} == {
            "skill_id": 7, "name": "shared", "description": "A shared skill", "tags": ["reports"], "content": "# Shared",
        }

    def test_a_skill_without_a_grant_is_left_out(self, session, grants):
        assert self.listed(self.read(session)) == [9]

    def test_the_groups_of_the_legacy_columns_open_nothing(self, session, grants):
        grants.join("reader", 7, tenant_id=TENANT)

        assert self.listed(self.read(session)) == [9]

    def test_a_revoked_grant_removes_the_skill_from_the_catalog(self, session, grants):
        grants.grant(7, GrantAction.EDIT, tenant_id=TENANT, user_id="reader")
        assert self.listed(self.read(session)) == [7, 9]

        grants.revoke(7, tenant_id=TENANT)

        assert self.listed(self.read(session)) == [9]

    def test_a_grant_of_another_tenant_opens_nothing(self, session, grants):
        grants.grant(7, GrantAction.EDIT, tenant_id="other", user_id="reader")

        assert self.listed(self.read(session)) == [9]

    def test_the_creator_sees_their_own_skill_without_a_grant(self, session, grants):
        assert self.listed(self.read(session, user_id="owner")) == [7, 8, 9]

    def test_the_grants_are_read_through_the_callers_session(self, session, grants):
        grants.grant(7, GrantAction.VIEW, tenant_id=TENANT, user_id="reader")

        self.read(session)

        session.scalars.assert_called_once()
        grants.open_session.assert_called_once_with(session)
        reads = grants.list_for_resources.call_args_list
        assert [(read.kwargs["tenant_id"], read.kwargs["resource_ids"]) for read in reads] == [(TENANT, ["7", "8", "9"])]

    def test_an_empty_selection_reads_nothing(self, session, grants):
        assert self.read(session, skill_ids=[]) == []

        session.scalars.assert_not_called()
        grants.list_for_resources.assert_not_called()

    def test_the_read_covers_the_requested_skills_of_the_tenant_that_are_not_deleted(self, session, grants):
        self.read(session, skill_ids=[9, 7])

        values = list(session.scalars.call_args.args[0].compile(dialect=postgresql.dialect()).params.values())
        # The selection keeps the requested ids; the tenant and the delete flag narrow the read.
        assert [9, 7] in values and TENANT in values and "Y" in values


class TestCreatorSkillTarget:
    """Editing a skill through a Creator conversation needs an ``edit`` grant; viewing is not enough."""

    TARGET = {"type": "skill", "id": 7}

    @pytest.fixture
    def session(self, mocker):
        session = mocker.Mock()
        session.scalar.return_value = mapped_row(7)
        opener = mocker.patch.object(creator_access, "get_db_session", side_effect=lambda: nullcontext(session))
        mocker.patch.object(creator_access, "tenant_membership_matches", return_value=True)
        mocker.patch.object(creator_access, "get_user_role_by_tenant", return_value="USER")
        session.opener = opener
        return session

    def authorize(self, user_id="reader"):
        return creator_access.authorize_creator_target(self.TARGET, user_id, TENANT)

    def test_an_edit_grant_opens_the_target(self, session, grants):
        grants.grant(7, GrantAction.EDIT, tenant_id=TENANT, user_id="reader")

        assert self.authorize() == self.TARGET

    def test_a_view_grant_does_not_open_the_target_for_editing(self, session, grants):
        grants.grant(7, GrantAction.VIEW, tenant_id=TENANT, user_id="reader")

        with pytest.raises(PermissionError, match=NOT_EDITABLE):
            self.authorize()

    def test_a_skill_without_a_grant_is_not_editable(self, session, grants):
        with pytest.raises(PermissionError, match=NOT_EDITABLE):
            self.authorize("stranger")

    def test_the_groups_of_the_legacy_columns_open_nothing(self, session, grants):
        grants.join("reader", 7, tenant_id=TENANT)

        with pytest.raises(PermissionError, match=NOT_EDITABLE):
            self.authorize()

    def test_a_revoked_grant_closes_the_target_again(self, session, grants):
        grants.grant(7, GrantAction.EDIT, tenant_id=TENANT, user_id="reader")
        assert self.authorize() == self.TARGET

        grants.revoke(7, tenant_id=TENANT)

        with pytest.raises(PermissionError, match=NOT_EDITABLE):
            self.authorize()

    def test_a_grant_of_another_tenant_opens_nothing(self, session, grants):
        grants.grant(7, GrantAction.EDIT, tenant_id="other", user_id="reader")

        with pytest.raises(PermissionError, match=NOT_EDITABLE):
            self.authorize()

    @pytest.mark.parametrize("caller", ["owner", "admin"])
    def test_the_creator_and_a_full_scope_role_edit_without_a_grant(self, session, grants, mocker, caller):
        mocker.patch.object(creator_access, "get_user_role_by_tenant", return_value="ADMIN" if caller == "admin" else "USER")

        assert self.authorize(caller) == self.TARGET

    def test_an_unknown_skill_is_refused_before_any_grant_is_read(self, session, grants):
        session.scalar.return_value = None

        with pytest.raises(PermissionError, match=NOT_EDITABLE):
            self.authorize()

        grants.list_for_resources.assert_not_called()

    def test_a_user_outside_the_tenant_is_refused_before_any_grant_is_read(self, session, grants, mocker):
        mocker.patch.object(creator_access, "tenant_membership_matches", return_value=False)

        with pytest.raises(PermissionError, match=NOT_EDITABLE):
            self.authorize()

        grants.list_for_resources.assert_not_called()

    def test_the_skill_is_looked_up_in_the_callers_tenant_with_one_opened_session(self, session, grants):
        grants.grant(7, GrantAction.EDIT, tenant_id=TENANT, user_id="reader")

        self.authorize()

        values = list(session.scalar.call_args.args[0].compile(dialect=postgresql.dialect()).params.values())
        assert 7 in values and TENANT in values and "Y" in values
        # The grants are read in the session the caller's request already opened.
        session.opener.assert_called_once_with()
        grants.open_session.assert_called_once()
        assert grants.open_session.call_args.args[0].enter_result is session


class TestWorkbenchAgentAuthorization:
    """The Agent grant is applied with the caller's role in the tenant that owns the Agent."""

    @pytest.fixture
    def lookup(self, mocker):
        return mocker.patch.object(workbench, "get_user_role_by_tenant", return_value="USER")

    def test_the_role_is_read_in_the_given_tenant(self, lookup, mocker):
        check = mocker.patch.object(workbench, "require_agent_runnable")

        workbench.authorize_workbench_agent({"tenant_id": "owner"}, "member", TENANT)

        lookup.assert_called_once_with(user_id="member", tenant_id=TENANT)
        check.assert_called_once_with({"tenant_id": "owner"}, user_id="member", user_role="USER")

    def test_without_a_tenant_the_role_is_read_in_the_tenants_of_the_agent(self, lookup, mocker):
        mocker.patch.object(workbench, "require_agent_runnable")

        workbench.authorize_workbench_agent({"tenant_id": "owner"}, "member")

        lookup.assert_called_once_with(user_id="member", tenant_id="owner")

    def test_without_either_the_lookup_names_no_tenant(self, lookup, mocker):
        mocker.patch.object(workbench, "require_agent_runnable")

        workbench.authorize_workbench_agent({}, "member")

        lookup.assert_called_once_with(user_id="member", tenant_id="")

    def test_the_refusal_of_the_agent_grant_is_passed_on(self, lookup, mocker):
        refusal = WorkbenchError("AGENT_RUN_FORBIDDEN", status_code=403)
        check = mocker.patch.object(workbench, "require_agent_runnable", side_effect=refusal)

        with pytest.raises(WorkbenchError, match="AGENT_RUN_FORBIDDEN"):
            workbench.authorize_workbench_agent({"tenant_id": "owner"}, "member", TENANT)

        check.assert_called_once()
