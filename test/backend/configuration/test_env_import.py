# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit contracts for the one-time upgrade environment import."""

import os
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from test.backend.configuration.test_catalog import EXPECTED_DEFAULTS


class _ScalarResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Session:
    """Stand in for a session whose query already filters migrated and retired rows."""

    def __init__(self, rows):
        self.rows = rows
        self.statements = []
        self.executions = []

    def scalars(self, _statement):
        from infrastructure.system_configuration.models import RESOURCE_DENYLIST_KEY

        selected = [
            row
            for row in self.rows
            if row.env_import_migrated == "N"
            and row.configuration_key != RESOURCE_DENYLIST_KEY
        ]
        return _ScalarResult(selected)

    def execute(self, statement, parameters=None):
        self.statements.append(str(statement))
        self.executions.append(
            (str(statement), parameters if parameters is not None else statement.compile().params)
        )


SEED_TIME = datetime(2026, 1, 1)


def _rows(values=None, migrated=(), page_saved=()):
    """Build stored rows; ``page_saved`` keys carry an operator and a later update."""
    return [
        SimpleNamespace(
            configuration_id=index + 1,
            configuration_key=key,
            configuration_value=value,
            env_import_migrated="Y" if key in migrated else "N",
            updated_by="ops-user" if key in page_saved else "system",
            create_time=SEED_TIME,
            update_time=SEED_TIME + timedelta(seconds=1) if key in page_saved else SEED_TIME,
        )
        for index, (key, value) in enumerate((values or EXPECTED_DEFAULTS).items())
    ]


@contextmanager
def _environment(values):
    """Expose only the managed keys the scenario declares."""
    previous = {key: os.environ.get(key) for key in EXPECTED_DEFAULTS}
    try:
        for key in EXPECTED_DEFAULTS:
            os.environ.pop(key, None)
        os.environ.update(values)
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _import(session, environment):
    from infrastructure.system_configuration.env_import import import_environment_values

    with _environment(environment):
        return import_environment_values(session)


def _updates(session):
    return [
        parameters
        for statement, parameters in session.executions
        if statement.startswith("UPDATE")
    ]


def test_import_takes_the_shared_writer_lock_before_reading():
    from infrastructure.system_configuration.repository import CONFIGURATION_LOCK_NAME

    session = _Session(_rows())

    _import(session, {"MAX_TENANT_COUNT": "500"})

    assert "pg_advisory_xact_lock" in session.statements[0]
    assert session.executions[0][1] == {"lock_name": CONFIGURATION_LOCK_NAME}


def test_every_evaluated_key_is_marked_and_only_changed_values_are_written():
    session = _Session(_rows())

    _import(session, {"MAX_TENANT_COUNT": "500"})

    updates = _updates(session)
    assert len(updates) == len(EXPECTED_DEFAULTS)
    assert all(parameters["env_import_migrated"] == "Y" for parameters in updates)
    written = [parameters for parameters in updates if "configuration_value" in parameters]
    assert len(written) == 1
    assert written[0]["configuration_value"] == 500


def test_environment_value_is_imported_while_stored_value_is_the_default():
    session = _Session(_rows())

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert written == {"MAX_TENANT_COUNT": 500}
    assert len(session.statements) == len(EXPECTED_DEFAULTS) + 1


def test_page_value_wins_over_environment_value():
    stored = {**EXPECTED_DEFAULTS, "MAX_TENANT_COUNT": 300}
    session = _Session(_rows(stored))

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert written == {}
    assert len(session.statements) == len(EXPECTED_DEFAULTS) + 1


def test_page_save_restoring_the_default_still_wins_over_the_environment():
    session = _Session(_rows(page_saved={"MAX_TENANT_COUNT"}))

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert written == {}
    # The key is still evaluated and marked, only the write is refused.
    assert len(session.statements) == len(EXPECTED_DEFAULTS) + 1


def test_row_without_an_updater_is_treated_as_seeded():
    rows = _rows()
    for row in rows:
        row.updated_by = None
    session = _Session(rows)

    assert _import(session, {"MAX_TENANT_COUNT": "500"}) == {"MAX_TENANT_COUNT": 500}


def test_page_save_by_an_operator_named_system_still_wins():
    rows = _rows()
    for row in rows:
        if row.configuration_key == "MAX_TENANT_COUNT":
            row.updated_by = "system"
            row.update_time = SEED_TIME + timedelta(seconds=1)
    session = _Session(rows)

    assert _import(session, {"MAX_TENANT_COUNT": "500"}) == {}


def test_page_owned_key_with_an_invalid_environment_value_does_not_block_the_batch():
    session = _Session(_rows(page_saved={"MAX_GROUPS_PER_TENANT"}))

    written = _import(
        session, {"MAX_GROUPS_PER_TENANT": "not-an-integer", "MAX_TENANT_COUNT": "500"}
    )

    assert written == {"MAX_TENANT_COUNT": 500}


def test_skipped_keys_keep_the_operator_that_saved_them():
    session = _Session(_rows(page_saved={"MAX_TENANT_COUNT"}))

    _import(session, {"MAX_TENANT_COUNT": "500", "MAX_USERS_PER_TENANT": "20000"})

    updates = [
        parameters
        for statement, parameters in session.executions
        if statement.startswith("UPDATE")
    ]
    assert all("updated_by" not in parameters or parameters["updated_by"] == "system" for parameters in updates)
    assert len([parameters for parameters in updates if "updated_by" in parameters]) == 1


def test_unset_keys_keep_the_database_value_and_are_marked_migrated():
    session = _Session(_rows())

    written = _import(session, {})

    assert written == {}
    assert len(session.statements) == len(EXPECTED_DEFAULTS) + 1


def test_already_migrated_keys_are_not_evaluated_again():
    session = _Session(_rows(migrated=set(EXPECTED_DEFAULTS)))

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert written == {}
    # Only the lock was taken; no migrated key was written or re-read.
    assert len(session.statements) == 1


def test_next_batch_keys_enter_the_scope_when_unmigrated():
    stored = {**EXPECTED_DEFAULTS, "MAX_TENANT_COUNT": 100}
    session = _Session(_rows(stored, migrated=set(EXPECTED_DEFAULTS) - {"MAX_TENANT_COUNT"}))

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert written == {"MAX_TENANT_COUNT": 500}
    assert len(session.statements) == 2


def test_invalid_environment_value_skips_only_its_own_key():
    session = _Session(_rows())

    written = _import(
        session, {"MAX_TENANT_COUNT": "500", "MAX_CONVERSATION_TURNS": "0"}
    )

    assert written == {"MAX_TENANT_COUNT": 500}
    updates = _updates(session)
    # The skipped key is still evaluated, so it is marked and never retried.
    assert len(updates) == len(EXPECTED_DEFAULTS)
    assert all(parameters["env_import_migrated"] == "Y" for parameters in updates)
    assert len([item for item in updates if "configuration_value" in item]) == 1


def test_non_numeric_value_skips_only_its_own_key():
    session = _Session(_rows())

    written = _import(
        session,
        {"MCP_REQUEST_TIMEOUT_SECONDS": "not-a-number", "MAX_TENANT_COUNT": "500"},
    )

    assert written == {"MAX_TENANT_COUNT": 500}


def test_a_wholly_invalid_environment_still_marks_every_key_migrated():
    session = _Session(_rows())

    written = _import(
        session, {"MAX_TENANT_COUNT": "bad", "MCP_REQUEST_TIMEOUT_SECONDS": "nan"}
    )

    assert written == {}
    updates = _updates(session)
    assert len(updates) == len(EXPECTED_DEFAULTS)
    assert all(parameters["env_import_migrated"] == "Y" for parameters in updates)
    assert all("configuration_value" not in parameters for parameters in updates)


def test_invalid_value_warning_names_the_key_without_the_raw_value(caplog):
    session = _Session(_rows())

    with caplog.at_level("WARNING"):
        written = _import(session, {"MAX_TENANT_COUNT": "secret-looking-value"})

    assert written == {}
    assert "MAX_TENANT_COUNT" in caplog.text
    assert "secret-looking-value" not in caplog.text


def test_boolean_and_number_kinds_are_parsed_from_the_environment():
    session = _Session(_rows())

    written = _import(
        session,
        {"LLM_INCLUDE_LOGPROBS": "TRUE", "MCP_REQUEST_TIMEOUT_SECONDS": "2.5"},
    )

    assert written == {"LLM_INCLUDE_LOGPROBS": True, "MCP_REQUEST_TIMEOUT_SECONDS": 2.5}


@pytest.mark.parametrize(
    "raw_value,expected",
    [
        ("true", True),
        ("TRUE", True),
        ("True", True),
        ("1", False),
        ("0", False),
        ("yes", False),
        ("on", False),
        ("maybe", False),
        ("FALSE", False),
        ("true ", False),
    ],
)
def test_boolean_follows_the_historical_environment_semantics(raw_value, expected):
    from infrastructure.system_configuration.env_import import collect_environment_changes

    with _environment({"LLM_INCLUDE_LOGPROBS": raw_value}):
        assert collect_environment_changes(["LLM_INCLUDE_LOGPROBS"]) == {
            "LLM_INCLUDE_LOGPROBS": expected
        }


def test_legacy_boolean_spelling_does_not_reject_the_batch():
    session = _Session(_rows())

    written = _import(session, {"LLM_INCLUDE_LOGPROBS": "1", "MAX_TENANT_COUNT": "500"})

    assert written == {"LLM_INCLUDE_LOGPROBS": False, "MAX_TENANT_COUNT": 500}
    assert len(session.statements) == len(EXPECTED_DEFAULTS) + 1


def test_boolean_page_value_wins_over_a_legacy_environment_spelling():
    stored = {**EXPECTED_DEFAULTS, "LLM_INCLUDE_LOGPROBS": True}
    session = _Session(_rows(stored))

    written = _import(session, {"LLM_INCLUDE_LOGPROBS": "1"})

    assert written == {}


def test_blank_environment_value_is_treated_as_unset():
    session = _Session(_rows())

    written = _import(
        session, {"MAX_TENANT_COUNT": "   ", "LLM_INCLUDE_LOGPROBS": ""}
    )

    # A blank boolean is unset, not an explicit false.
    assert written == {}


def test_unmanaged_environment_variables_are_ignored():
    from infrastructure.system_configuration.env_import import collect_environment_changes

    os.environ["MAX_SUPER_ADMIN_COUNT"] = "7"
    try:
        changes = collect_environment_changes(EXPECTED_DEFAULTS)
    finally:
        os.environ.pop("MAX_SUPER_ADMIN_COUNT", None)

    assert "MAX_SUPER_ADMIN_COUNT" not in changes


def test_migrated_key_with_an_invalid_environment_value_does_not_block_a_new_key():
    session = _Session(_rows(migrated=set(EXPECTED_DEFAULTS) - {"MAX_SKILLS_PER_TENANT"}))

    written = _import(
        session, {"MAX_TENANT_COUNT": "bad", "MAX_SKILLS_PER_TENANT": "2500"}
    )

    assert written == {"MAX_SKILLS_PER_TENANT": 2500}


def test_catalog_key_missing_from_the_table_is_never_parsed():
    rows = [row for row in _rows() if row.configuration_key != "MAX_SKILL_UPLOAD_SIZE_MB"]
    session = _Session(rows)

    written = _import(
        session, {"MAX_SKILL_UPLOAD_SIZE_MB": "bad", "MAX_TENANT_COUNT": "500"}
    )

    assert written == {"MAX_TENANT_COUNT": 500}


def test_table_key_outside_the_catalog_is_neither_written_nor_marked():
    unmanaged = SimpleNamespace(
        configuration_id=999,
        configuration_key="FUTURE_BATCH_KEY",
        configuration_value=5,
        env_import_migrated="N",
        updated_by="system",
    )
    session = _Session(_rows() + [unmanaged])

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert written == {"MAX_TENANT_COUNT": 500}
    # The lock plus one statement per managed key; the unmanaged row is untouched.
    assert len(session.statements) == len(EXPECTED_DEFAULTS) + 1


def test_non_finite_numbers_skip_only_their_own_key():
    for raw_value in ("nan", "inf", "-inf"):
        session = _Session(_rows())

        written = _import(
            session,
            {"MCP_REQUEST_TIMEOUT_SECONDS": raw_value, "MAX_TENANT_COUNT": "500"},
        )

        assert written == {"MAX_TENANT_COUNT": 500}


def test_decimal_value_for_an_integer_key_skips_only_that_key():
    session = _Session(_rows())

    written = _import(session, {"MAX_TENANT_COUNT": "1.5", "MAX_USERS_PER_TENANT": "20"})

    assert written == {"MAX_USERS_PER_TENANT": 20}


def test_import_does_not_write_when_nothing_is_unmigrated():
    session = _Session([])

    assert _import(session, {"MAX_TENANT_COUNT": "500"}) == {}
    # Only the lock was taken; nothing was written.
    assert len(session.statements) == 1
