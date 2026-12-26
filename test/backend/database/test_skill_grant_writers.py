# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Grant writing in the Skill repository: one transaction, summary columns and the lock order."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from contracts.errors.exceptions import ValidationError
from management.db.models import SkillInfo
from management.db.skill import repository
from permission.authorization.grants import GrantScope, ResourceType
from test.backend.configuration.helpers import system_config_snapshot

TENANT = "a"
ITEMS = [(7, "edit"), (8, "view")]


def compiled(statement):
    return statement.compile(dialect=postgresql.dialect())


@pytest.fixture
def store(mocker):
    """The grant table write; the repository helper around it stays real."""
    return mocker.patch.object(repository.grant_storage, "replace")


@pytest.fixture
def erase(mocker):
    """The grant table delete; the repository call around it stays real."""
    return mocker.patch.object(repository.grant_storage, "delete")


@pytest.fixture
def session(mocker, monkeypatch):
    session = MagicMock()

    def flush():
        # A real session assigns the Skill id when the new row is flushed.
        if session.add.called:
            setattr(session.add.call_args.args[0], "skill_id", 42)

    session.flush.side_effect = flush
    session.scalar.return_value = None  # No pinned skill versions.
    opener = MagicMock(side_effect=lambda existing=None: nullcontext(existing or session))
    mocker.patch.object(repository, "get_db_session", opener)
    monkeypatch.setattr(repository, "get_config_snapshot", lambda: system_config_snapshot())
    mocker.patch.object(repository, "retire_inactive_skill_listings")
    return SimpleNamespace(session=session, opener=opener)


class TestCreateSkill:
    def test_grants_are_written_in_the_transaction_of_the_new_skill(self, session, store):
        def write(*_args, **_kwargs):
            # The Skill row is flushed, and its id assigned, before its grants are written.
            assert session.session.flush.call_count == 1
            # Nothing is committed before the grant write succeeded.
            session.session.commit.assert_not_called()

        store.side_effect = write
        data = {"name": "skill", "description": "A skill", "created_by": "author", "updated_by": "author"}

        created = repository.create_skill(data, TENANT, grant_items=ITEMS)

        row = session.session.add.call_args.args[0]
        assert (row.skill_id, row.tenant_id, row.created_by) == (42, TENANT, "author")
        store.assert_called_once_with(
            session.session,
            tenant_id=TENANT,
            resource_type=ResourceType.SKILL,
            resource_id="42",
            actor_id="author",
            scope=GrantScope.GROUPS,
            items=ITEMS,
        )
        # The legacy columns hold a summary of the grants that were written.
        assert (row.group_ids, row.ingroup_permission) == ("7,8", "READ_ONLY")
        assert (created["group_ids"], created["ingroup_permission"]) == ([7, 8], "READ_ONLY")
        session.session.flush.assert_called_once_with()

    def test_a_skill_created_without_a_grant_statement_gets_none(self, session, store):
        created = repository.create_skill({"name": "skill", "created_by": "author"}, TENANT)

        store.assert_not_called()
        row = session.session.add.call_args.args[0]
        assert (row.group_ids, row.ingroup_permission) == (None, None)
        assert (created["group_ids"], created["ingroup_permission"]) == ([], None)

    def test_an_empty_grant_list_leaves_the_skill_private(self, session, store):
        created = repository.create_skill({"name": "skill", "created_by": "author"}, TENANT, grant_items=[])

        store.assert_called_once_with(
            session.session,
            tenant_id=TENANT,
            resource_type=ResourceType.SKILL,
            resource_id="42",
            actor_id="author",
            scope=GrantScope.GROUPS,
            items=[],
        )
        row = session.session.add.call_args.args[0]
        assert (row.group_ids, row.ingroup_permission) == ("", "PRIVATE")
        assert (created["group_ids"], created["ingroup_permission"]) == ([], "PRIVATE")

    @pytest.mark.parametrize("grant_items", [ITEMS, []])
    def test_a_rejected_grant_fails_the_creation(self, session, store, grant_items):
        store.side_effect = ValidationError("Grant groups must be active and belong to the resource tenant")

        with pytest.raises(ValidationError, match="active and belong to the resource tenant"):
            repository.create_skill({"name": "skill"}, TENANT, grant_items=grant_items)

        session.session.commit.assert_not_called()


class TestUpdateSkill:
    @pytest.fixture
    def row(self, session):
        row = SkillInfo(skill_id=7, skill_name="skill", tenant_id=TENANT, group_ids="7", ingroup_permission="EDIT")
        session.session.query.return_value.filter.return_value.first.return_value = row
        return row

    def test_the_row_is_updated_and_then_the_grants_are_replaced(self, session, store, row):
        def write(*_args, **_kwargs):
            # The row UPDATE has been executed, and nothing committed, when the grants are written.
            assert session.session.execute.call_count == 1
            session.session.commit.assert_not_called()

        store.side_effect = write

        repository.update_skill("skill", {"description": "New"}, TENANT, "editor", grant_items=[(8, "view")])

        store.assert_called_once_with(
            session.session,
            tenant_id=TENANT,
            resource_type=ResourceType.SKILL,
            resource_id="7",
            actor_id="editor",
            scope=GrantScope.GROUPS,
            items=[(8, "view")],
        )
        params = compiled(session.session.execute.call_args.args[0]).params
        # The row carries the summary of the grants that were written.
        assert (params["group_ids"], params["ingroup_permission"]) == ("8", "READ_ONLY")
        assert (params["skill_description"], params["updated_by"]) == ("New", "editor")
        session.session.flush.assert_called_once_with()

    def test_an_update_without_grants_leaves_them_untouched(self, session, store, row):
        repository.update_skill("skill", {"description": "New"}, TENANT, "editor")

        store.assert_not_called()
        params = compiled(session.session.execute.call_args.args[0]).params
        assert "group_ids" not in params
        assert "ingroup_permission" not in params
        assert params["skill_description"] == "New"

    def test_legacy_fields_of_the_request_do_not_override_the_written_grants(self, session, store, row):
        repository.update_skill(
            "skill", {"group_ids": [9], "ingroup_permission": "EDIT"}, TENANT, "editor", grant_items=[(11, "view")]
        )

        # The summary columns show the grants that were written, not the request's legacy fields.
        params = compiled(session.session.execute.call_args.args[0]).params
        assert (params["group_ids"], params["ingroup_permission"]) == ("11", "READ_ONLY")
        assert store.call_args.kwargs["items"] == [(11, "view")]

    def test_an_unknown_skill_writes_no_grant(self, session, store, row):
        session.session.query.return_value.filter.return_value.first.return_value = None

        with pytest.raises(ValueError, match="Skill not found: skill"):
            repository.update_skill("skill", {"description": "New"}, TENANT, "editor", grant_items=ITEMS)

        store.assert_not_called()
        session.session.commit.assert_not_called()


class TestUpdateSkillById:
    @pytest.fixture
    def row(self, session):
        row = SkillInfo(skill_id=7, skill_name="skill", tenant_id=TENANT)
        session.session.query.return_value.filter.return_value.first.return_value = row
        return row

    def test_the_grants_are_replaced_by_id(self, session, store, row):
        repository.update_skill_by_id(7, {"description": "New"}, TENANT, "editor", grant_items=ITEMS)

        store.assert_called_once_with(
            session.session,
            tenant_id=TENANT,
            resource_type=ResourceType.SKILL,
            resource_id="7",
            actor_id="editor",
            scope=GrantScope.GROUPS,
            items=ITEMS,
        )
        params = compiled(session.session.execute.call_args.args[0]).params
        assert (params["group_ids"], params["ingroup_permission"]) == ("7,8", "READ_ONLY")
        session.session.flush.assert_called_once_with()
        session.session.commit.assert_not_called()

    def test_an_update_without_grants_leaves_them_untouched(self, session, store, row):
        repository.update_skill_by_id(7, {"description": "New"}, TENANT, "editor")

        store.assert_not_called()
        params = compiled(session.session.execute.call_args.args[0]).params
        assert "group_ids" not in params
        assert "ingroup_permission" not in params

    def test_an_unknown_skill_writes_no_grant(self, session, store, row):
        session.session.query.return_value.filter.return_value.first.return_value = None

        with pytest.raises(ValueError, match="Skill not found: 7"):
            repository.update_skill_by_id(7, {"description": "New"}, TENANT, "editor", grant_items=ITEMS)

        store.assert_not_called()
        session.session.commit.assert_not_called()


class TestDeleteSkill:
    @pytest.fixture
    def row(self, session):
        row = SkillInfo(skill_id=7, skill_name="skill", tenant_id=TENANT, delete_flag="N")
        session.session.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = row
        return row

    @pytest.mark.parametrize("updated_by", ["editor", None])
    def test_deleting_a_skill_removes_its_grants_in_the_same_transaction(self, session, erase, row, updated_by):
        def remove(*_args, **_kwargs):
            # The skill row is locked and marked deleted before its grants are removed.
            assert row.delete_flag == "Y"
            session.session.query.return_value.filter.return_value.with_for_update.return_value.first.assert_called_once_with()

        erase.side_effect = remove

        assert repository.delete_skill("skill", TENANT, updated_by) is True

        erase.assert_called_once_with(
            session.session, tenant_id=TENANT, resource_type=ResourceType.SKILL, resource_id="7",
            actor_id=updated_by,
        )
        assert row.updated_by == updated_by

    def test_an_unknown_or_already_deleted_skill_removes_no_grant(self, session, erase, row):
        session.session.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = None

        assert repository.delete_skill("skill", TENANT, "editor") is False

        erase.assert_not_called()
        assert row.delete_flag == "N"
