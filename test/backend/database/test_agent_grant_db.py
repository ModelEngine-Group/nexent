# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Grant writing in the Agent repository: one transaction, summary columns and the lock order."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from contracts.agent.requests import AgentInfoRequest
from contracts.errors.exceptions import ValidationError
from management.db.agent import repository
from management.db.models import AgentInfo
from permission.authorization.grants import GrantScope, ResourceType

TENANT = "a"
ITEMS = [(7, "edit"), (8, "view")]


def compiled(statement):
    return statement.compile(dialect=postgresql.dialect())


@pytest.fixture
def store(mocker):
    """The grant table write; the repository helper around it stays real."""
    return mocker.patch.object(repository.grant_storage, "replace")


@pytest.fixture
def session(mocker):
    session = MagicMock()

    def flush():
        # A real session assigns the Agent id when the new row is flushed.
        setattr(session.add.call_args.args[0], "agent_id", 42)

    session.flush.side_effect = flush
    opener = MagicMock(side_effect=lambda: nullcontext(session))
    mocker.patch.object(repository, "get_db_session", opener)
    mocker.patch.object(repository, "_enforce_tenant_agent_limit")
    return SimpleNamespace(session=session, opener=opener)


class TestCreateAgent:
    def test_grants_are_written_in_the_transaction_of_the_new_agent(self, session, store):
        def write(*_args, **_kwargs):
            # The Agent row is flushed, and its id assigned, before its grants are written.
            assert session.session.flush.call_count == 1

        store.side_effect = write

        created = repository.create_agent({"name": "agent", "display_name": "Agent"}, TENANT, "author", grant_items=ITEMS)

        row = session.session.add.call_args.args[0]
        assert (row.agent_id, row.tenant_id, row.created_by) == (42, TENANT, "author")
        store.assert_called_once_with(
            session.session, tenant_id=TENANT, resource_type=ResourceType.AGENT, resource_id="42", actor_id="author",
            scope=GrantScope.GROUPS, items=ITEMS,
        )
        # The legacy columns hold a summary of the grants that were written.
        assert (row.group_ids, row.ingroup_permission) == ("7,8", "READ_ONLY")
        assert created["group_ids"] == "7,8"
        assert store.call_args.kwargs["items"] == ITEMS

    def test_an_agent_created_without_grants_gets_none(self, session, store):
        created = repository.create_agent({"name": "agent"}, TENANT, "author")

        store.assert_not_called()
        row = session.session.add.call_args.args[0]
        assert (row.group_ids, row.ingroup_permission) == (None, None)
        assert created["group_ids"] is None

    def test_an_empty_grant_list_leaves_the_agent_private(self, session, store):
        created = repository.create_agent({"name": "agent"}, TENANT, "author", grant_items=[])

        store.assert_called_once_with(
            session.session, tenant_id=TENANT, resource_type=ResourceType.AGENT, resource_id="42", actor_id="author",
            scope=GrantScope.GROUPS, items=[],
        )
        row = session.session.add.call_args.args[0]
        assert (row.group_ids, row.ingroup_permission) == ("", "PRIVATE")
        assert created["group_ids"] == ""

    def test_a_rejected_grant_fails_the_creation(self, session, store):
        store.side_effect = ValidationError("Grant groups must be active and belong to the resource tenant")

        with pytest.raises(ValidationError, match="active and belong to the resource tenant"):
            repository.create_agent({"name": "agent"}, TENANT, "author", grant_items=[(99, "view")])


class TestUpdateAgent:
    @pytest.fixture
    def row(self, session):
        row = AgentInfo(agent_id=7, tenant_id=TENANT, version_no=0, group_ids="7", ingroup_permission="EDIT")
        session.session.query.return_value.filter.return_value.first.return_value = row
        session.session.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = row
        return row

    def test_the_row_is_locked_before_the_grants_are_replaced(self, session, store, row):
        def write(*_args, **_kwargs):
            # The row lock is taken by the ``FOR UPDATE`` read that precedes the grant write.
            assert session.session.query.return_value.filter.return_value.with_for_update.return_value.first.call_count == 1

        store.side_effect = write

        repository.update_agent(7, AgentInfoRequest(agent_id=7, display_name="Renamed"), "editor", grant_items=[(8, "view")])

        query = session.session.query.return_value.filter.return_value
        query.with_for_update.assert_called_once_with()
        assert query.first.called is False
        store.assert_called_once_with(
            session.session, tenant_id=TENANT, resource_type=ResourceType.AGENT, resource_id="7", actor_id="editor",
            scope=GrantScope.GROUPS, items=[(8, "view")],
        )
        assert (row.group_ids, row.ingroup_permission) == ("8", "READ_ONLY")
        assert (row.display_name, row.updated_by) == ("Renamed", "editor")

    def test_an_update_without_grants_leaves_them_untouched(self, session, store, row):
        repository.update_agent(7, AgentInfoRequest(agent_id=7, display_name="Renamed"), "editor")

        query = session.session.query.return_value.filter.return_value
        query.with_for_update.assert_not_called()
        store.assert_not_called()
        assert (row.group_ids, row.ingroup_permission) == ("7", "EDIT")
        assert row.display_name == "Renamed"

    def test_legacy_fields_of_the_request_do_not_reach_the_columns(self, session, store, row):
        request = AgentInfoRequest(agent_id=7, group_ids=[9], ingroup_permission="EDIT")

        repository.update_agent(7, request, "editor", grant_items=[(11, "view")])

        # The request still carries the old fields; the columns show the grants that were written.
        assert (row.group_ids, row.ingroup_permission) == ("11", "READ_ONLY")

    def test_an_unknown_agent_writes_no_grant(self, session, store, row):
        session.session.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = None

        with pytest.raises(ValueError, match="Agent not found"):
            repository.update_agent(7, AgentInfoRequest(agent_id=7, display_name="Renamed"), "editor", grant_items=ITEMS)

        store.assert_not_called()

    def test_a_system_agent_refuses_the_update_before_any_grant_write(self, session, store, row):
        row.agent_origin = "SYSTEM"

        with pytest.raises(ValueError, match="System Agent is managed by the platform"):
            repository.update_agent(7, AgentInfoRequest(agent_id=7, display_name="Renamed"), "editor", grant_items=ITEMS)

        store.assert_not_called()


class TestUpdateAgentDraftFields:
    FIELDS = {"display_name": "Renamed", "updated_by": "editor"}

    def test_grants_are_replaced_once_the_row_matches(self, session, store):
        session.session.execute.return_value.rowcount = 1

        count = repository.update_agent_draft_fields(7, TENANT, self.FIELDS, grant_items=ITEMS)

        assert count == 1
        store.assert_called_once_with(
            session.session, tenant_id=TENANT, resource_type=ResourceType.AGENT, resource_id="7", actor_id="editor",
            scope=GrantScope.GROUPS, items=ITEMS,
        )

    def test_the_update_carries_the_summary_columns(self, session, store):
        session.session.execute.return_value.rowcount = 1

        repository.update_agent_draft_fields(7, TENANT, self.FIELDS, grant_items=ITEMS)

        params = compiled(session.session.execute.call_args.args[0]).params
        assert (params["group_ids"], params["ingroup_permission"]) == ("7,8", "READ_ONLY")
        assert (params["display_name"], params["updated_by"]) == ("Renamed", "editor")

    def test_grants_stay_when_no_row_matches(self, session, store):
        session.session.execute.return_value.rowcount = 0

        count = repository.update_agent_draft_fields(7, TENANT, self.FIELDS, grant_items=ITEMS)

        assert count == 0
        store.assert_not_called()

    @pytest.mark.parametrize("previous,condition", [
        (
            {"group_ids": "7", "ingroup_permission": "EDIT"},
            "nexent.ag_tenant_agent_t.group_ids = :group_ids_1 AND nexent.ag_tenant_agent_t.ingroup_permission = :ingroup_permission_1",
        ),
        ({"group_ids": None}, "nexent.ag_tenant_agent_t.group_ids IS NULL"),
    ])
    def test_the_previous_summary_guards_against_a_concurrent_grant_change(self, session, store, previous, condition):
        """The update only lands while the summary columns still show what the editor read."""
        session.session.execute.return_value.rowcount = 0

        repository.update_agent_draft_fields(7, TENANT, self.FIELDS, expected_fields=previous, grant_items=ITEMS)

        where = str(session.session.execute.call_args.args[0].whereclause)
        assert condition in where
        store.assert_not_called()

    def test_fields_without_grants_leave_the_columns_out_of_the_update(self, session, store):
        session.session.execute.return_value.rowcount = 1

        repository.update_agent_draft_fields(7, TENANT, {"display_name": "Renamed"})

        params = compiled(session.session.execute.call_args.args[0]).params
        assert "group_ids" not in params
        assert "ingroup_permission" not in params
        store.assert_not_called()

    def test_no_fields_means_nothing_is_written(self, session, store):
        assert repository.update_agent_draft_fields(7, TENANT, {}, grant_items=ITEMS) == 0

        session.opener.assert_not_called()
        store.assert_not_called()
