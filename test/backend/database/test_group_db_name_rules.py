# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Group names at the database layer: trimmed, bounded and free of the path separator, inside the tenant lock."""
from unittest.mock import MagicMock

import pytest

from contracts.errors.exceptions import ValidationError
from contracts.access.identity import GROUP_NAME_MAX_LENGTH
from management.db.identity import group as group_db
from test.backend.configuration.helpers import system_config_snapshot

TENANT = "tenant-a"
TOO_LONG = f"Group name cannot exceed {GROUP_NAME_MAX_LENGTH} characters"
PATH_SEPARATOR = "Group name cannot contain '/'"


class _Group:
    """Stored group row carrying only the columns a rename reads."""

    def __init__(self, parent_group_id=None):
        self.group_id = 12
        self.tenant_id = TENANT
        self.parent_group_id = parent_group_id
        self.group_name = "Before"


def _query(*, first=None, count=0, update=0):
    """Build one session.query() result whose filter chain ends in first/count/update."""
    query = MagicMock()
    filtered = query.filter.return_value
    filtered.filter.return_value = filtered
    filtered.first.return_value = first
    filtered.count.return_value = count
    filtered.update.return_value = update
    return query


@pytest.fixture
def session(monkeypatch):
    """One mock session that every group write of the test uses, whether it owns or borrows it."""
    session = MagicMock(name="session")
    owned = MagicMock(name="owned_session")
    owned.__enter__.return_value = session
    owned.__exit__.return_value = None
    monkeypatch.setattr(group_db, "get_db_session", lambda db_session=None: owned)
    return session


@pytest.fixture(autouse=True)
def default_group_limit(monkeypatch):
    """A create that passes the name checks still reads the tenant group limit."""
    monkeypatch.setattr(group_db, "get_config_snapshot", system_config_snapshot)


@pytest.fixture
def sibling_spy(monkeypatch):
    """Record the arguments of the real sibling check while it still runs."""
    spy = MagicMock(name="_sibling_name_exists", wraps=group_db._sibling_name_exists)
    monkeypatch.setattr(group_db, "_sibling_name_exists", spy)
    return spy


@pytest.fixture
def stored_group(monkeypatch):
    """A group model double that records the name a new group is given."""
    model = MagicMock(name="TenantGroupInfo")
    model.return_value.group_id = 12
    monkeypatch.setattr(group_db, "TenantGroupInfo", model)
    return model


def _calls(session):
    """Names of the session calls in order."""
    return ["session." + name for name, _, _ in session.mock_calls if "()" not in name]


def _create_queries():
    """Queue the sibling check and the tenant group count of a top-level create."""
    return [_query(), _query(count=0)]


@pytest.mark.parametrize(
    "supplied, stored",
    [
        pytest.param("  Sales  ", "Sales", id="trimmed"),
        pytest.param(f" {'x' * GROUP_NAME_MAX_LENGTH} ", "x" * GROUP_NAME_MAX_LENGTH, id="at-the-limit-after-trimming"),
    ],
)
def test_add_group_stores_the_name_without_surrounding_whitespace(session, stored_group, supplied, stored):
    session.query.side_effect = _create_queries()

    group_db.add_group(TENANT, supplied, created_by="admin-a")

    assert stored_group.call_args.kwargs["group_name"] == stored


def test_add_group_compares_the_stored_form_of_the_name_with_the_siblings(session, stored_group, sibling_spy):
    """"Sales" and " Sales " are one name, so the padded duplicate is still found."""
    session.query.side_effect = [_query(first=_Group()), _query(count=0)]

    with pytest.raises(ValidationError, match="Group name 'Sales' already exists under this parent"):
        group_db.add_group(TENANT, " Sales ")

    # The tenant, the trimmed name and the parent are what the sibling check receives.
    assert sibling_spy.call_args.args[1:] == (TENANT, "Sales", None)
    stored_group.assert_not_called()


@pytest.mark.parametrize(
    "supplied, reason",
    [
        pytest.param("", "Group name cannot be empty", id="empty"),
        pytest.param("   ", "Group name cannot be empty", id="spaces-only"),
        pytest.param("x" * (GROUP_NAME_MAX_LENGTH + 1), TOO_LONG, id="one-character-too-long"),
        pytest.param(f" {'x' * (GROUP_NAME_MAX_LENGTH + 1)} ", TOO_LONG, id="too-long-after-trimming"),
        pytest.param("R&D/EMEA", PATH_SEPARATOR, id="path-separator-inside"),
        pytest.param("/Sales", PATH_SEPARATOR, id="leading-separator"),
        pytest.param(123, "Group name must be text", id="not-text"),
    ],
)
def test_add_group_refuses_a_name_that_breaks_the_rules_and_writes_nothing(session, stored_group, supplied, reason):
    """A name that could not be stored, or that would break the displayed location, is refused."""
    session.query.side_effect = _create_queries()

    with pytest.raises(ValidationError, match=reason):
        group_db.add_group(TENANT, supplied, created_by="admin-a")

    stored_group.assert_not_called()
    session.add.assert_not_called()
    session.flush.assert_not_called()


def test_add_group_checks_the_name_inside_the_tenant_lock(session, stored_group):
    """The name is decided once the tenant lock is held, before the sibling check."""
    session.query.side_effect = _create_queries()

    with pytest.raises(ValidationError, match=PATH_SEPARATOR):
        group_db.add_group(TENANT, "R&D/EMEA")

    assert _calls(session) == ["session.execute"]
    assert session.execute.call_args.args[1] == {"lock_key": f"tenant-group-limit:{TENANT}"}


def test_modify_group_writes_the_name_without_surrounding_whitespace(session):
    update_query = _query(update=1)
    session.query.side_effect = [_query(first=_Group()), _query(first=None), update_query]

    assert group_db.modify_group(12, {"group_name": "  After  "}, updated_by="admin-a") is True

    update_query.filter.return_value.update.assert_called_once_with(
        {"group_name": "After", "updated_by": "admin-a"}, synchronize_session=False
    )


def test_modify_group_compares_the_stored_form_of_the_name_with_the_siblings(session, sibling_spy):
    """"After" and " After " are one name, so the padded rename is still a duplicate."""
    update_query = _query(update=0)
    session.query.side_effect = [_query(first=_Group(parent_group_id=5)), _query(first=_Group()), update_query]

    with pytest.raises(ValidationError, match="Group name 'After' already exists under this parent"):
        group_db.modify_group(12, {"group_name": " After "}, updated_by="admin-a")

    # The tenant, the trimmed name, the group's own parent and the ID of the
    # group being renamed are what the sibling check receives.
    assert sibling_spy.call_args.args[1:] == (TENANT, "After", 5)
    assert sibling_spy.call_args.kwargs == {"exclude_group_id": 12}
    update_query.filter.return_value.update.assert_not_called()


@pytest.mark.parametrize(
    "supplied, reason",
    [
        pytest.param("", "Group name cannot be empty", id="empty-name-is-no-longer-written"),
        pytest.param("   ", "Group name cannot be empty", id="spaces-only"),
        pytest.param("x" * (GROUP_NAME_MAX_LENGTH + 1), TOO_LONG, id="too-long"),
        pytest.param("R&D/EMEA", PATH_SEPARATOR, id="path-separator"),
    ],
)
def test_modify_group_refuses_a_name_that_breaks_the_rules_and_writes_nothing(session, supplied, reason):
    """An unacceptable name never reaches the UPDATE, not even an empty one."""
    update_query = _query(update=0)
    session.query.side_effect = [_query(first=_Group()), update_query]

    with pytest.raises(ValidationError, match=reason):
        group_db.modify_group(12, {"group_name": supplied}, updated_by="admin-a")

    assert session.query.call_count == 1
    update_query.filter.return_value.update.assert_not_called()


def test_modify_group_keeps_the_lock_free_path_for_an_update_without_a_name(session):
    """Only a rename needs the lock; a description-only update takes the plain path."""
    update_query = _query(update=1)
    session.query.side_effect = [update_query]

    assert group_db.modify_group(12, {"group_description": "New text"}) is True

    session.execute.assert_not_called()
    update_query.filter.return_value.update.assert_called_once_with(
        {"group_description": "New text"}, synchronize_session=False
    )
