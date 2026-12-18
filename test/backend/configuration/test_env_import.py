# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit contracts for the one-time upgrade environment import."""

import os
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from infrastructure.system_configuration.catalog import DEFAULT_CATALOG
from infrastructure.system_configuration.env_import import ENV_IMPORT_KEYS
from infrastructure.system_configuration.models import RESOURCE_DENYLIST_KEY


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Session:
    """Stand in for a session that answers the stored-row query from a fixture."""

    def __init__(self, rows):
        self.rows = rows
        self.executions = []

    def execute(self, statement, parameters=None):
        sql = str(statement)
        self.executions.append((sql, parameters))
        if sql.startswith("SELECT configuration_key"):
            selected = set(parameters["keys"])
            return _Result(
                [row for row in self.rows if row.configuration_key in selected]
            )
        return _Result([])

    @property
    def statements(self):
        return [sql for sql, _ in self.executions]

    @property
    def writes(self):
        return [
            (sql, parameters)
            for sql, parameters in self.executions
            if sql.startswith(("INSERT", "UPDATE"))
        ]


SEED_TIME = datetime(2026, 1, 1)
LATER_TIME = SEED_TIME + timedelta(seconds=1)


def _row(
    key,
    *,
    actor="system",
    touched=False,
    delete_flag="N",
    value=None,
):
    return SimpleNamespace(
        configuration_key=key,
        configuration_value=(
            DEFAULT_CATALOG.defaults[key] if value is None else value
        ),
        updated_by=actor,
        create_time=SEED_TIME,
        update_time=LATER_TIME if touched else SEED_TIME,
        delete_flag=delete_flag,
    )


def _rows(
    *,
    page_saved=(),
    imported=(),
    retired=(),
    missing=(),
    anonymous=(),
    values=None,
):
    """Build stored rows; touched rows carry a later update time."""
    values = values or {}
    rows = []
    for key in ENV_IMPORT_KEYS:
        if key in missing:
            continue
        if key in retired:
            rows.append(
                _row(key, delete_flag="Y", value=values.get(key))
            )
            continue
        actor = "ops-user" if key in page_saved else None if key in anonymous else "system"
        rows.append(
            _row(
                key,
                actor=actor,
                touched=key in page_saved or key in imported,
                value=values.get(key),
            )
        )
    return rows


@contextmanager
def _environment(values):
    """Expose only the managed keys the scenario declares."""
    previous = {key: os.environ.get(key) for key in ENV_IMPORT_KEYS}
    try:
        for key in ENV_IMPORT_KEYS:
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


def test_import_takes_the_shared_writer_lock_before_touching_the_table():
    from infrastructure.system_configuration.repository import CONFIGURATION_LOCK_NAME

    session = _Session(_rows())

    _import(session, {"MAX_TENANT_COUNT": "500"})

    assert "pg_advisory_xact_lock" in session.statements[0]
    assert session.executions[0][1] == {"lock_name": CONFIGURATION_LOCK_NAME}


def test_import_creates_the_schema_and_table_before_reading_rows():
    session = _Session(_rows())

    _import(session, {})

    assert session.statements[1] == "CREATE SCHEMA IF NOT EXISTS nexent"
    assert session.statements[2].startswith(
        "CREATE TABLE IF NOT EXISTS nexent.sys_configuration_t"
    )
    assert session.statements[3].startswith("SELECT configuration_key")


def test_fresh_install_writes_every_managed_key_with_the_defaults():
    session = _Session([])

    written = _import(session, {})

    assert written == dict(DEFAULT_CATALOG.defaults)
    assert len(session.writes) == len(ENV_IMPORT_KEYS)
    assert all(sql.startswith("INSERT") for sql, _ in session.writes)


def test_fresh_install_prefers_the_environment_over_the_defaults():
    session = _Session([])

    written = _import(session, {"MAX_TENANT_COUNT": "500", "LLM_INCLUDE_LOGPROBS": "true"})

    assert written["MAX_TENANT_COUNT"] == 500
    assert written["LLM_INCLUDE_LOGPROBS"] is True
    assert written["MAX_USERS_PER_TENANT"] == DEFAULT_CATALOG.defaults["MAX_USERS_PER_TENANT"]


def test_environment_value_replaces_the_default_on_an_untouched_seed_row():
    session = _Session(_rows())

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert written["MAX_TENANT_COUNT"] == 500
    assert len(session.writes) == len(ENV_IMPORT_KEYS)
    assert all(sql.startswith("UPDATE") for sql, _ in session.writes)


def test_unset_key_is_written_with_the_catalog_default():
    session = _Session(_rows())

    written = _import(session, {})

    assert written == dict(DEFAULT_CATALOG.defaults)


def test_page_saved_row_is_never_written():
    session = _Session(_rows(page_saved={"MAX_TENANT_COUNT"}))

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert "MAX_TENANT_COUNT" not in written
    assert len(session.writes) == len(ENV_IMPORT_KEYS) - 1


def test_page_save_by_an_operator_named_system_still_wins():
    rows = [
        _row(key, touched=key == "MAX_TENANT_COUNT")
        for key in ENV_IMPORT_KEYS
    ]
    session = _Session(rows)

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert "MAX_TENANT_COUNT" not in written


def test_row_without_an_updater_is_treated_as_seeded():
    session = _Session(_rows(anonymous={"MAX_TENANT_COUNT"}))

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert written["MAX_TENANT_COUNT"] == 500


def test_operator_owned_row_with_untouched_timestamps_is_not_written():
    rows = [
        _row(key, actor="ops-user" if key == "MAX_TENANT_COUNT" else "system")
        for key in ENV_IMPORT_KEYS
    ]
    session = _Session(rows)

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert "MAX_TENANT_COUNT" not in written


def test_already_imported_row_is_not_written_again():
    session = _Session(_rows(imported={"MAX_TENANT_COUNT"}))

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert "MAX_TENANT_COUNT" not in written


def test_a_second_run_after_a_full_import_writes_nothing():
    session = _Session(_rows(imported=set(ENV_IMPORT_KEYS)))

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert written == {}
    assert session.writes == []


def test_owned_row_environment_value_is_never_parsed(caplog):
    session = _Session(_rows(imported=set(ENV_IMPORT_KEYS)))

    with caplog.at_level("WARNING"):
        _import(session, {"MAX_TENANT_COUNT": "not-an-integer"})

    assert caplog.text == ""


def test_retired_key_is_not_brought_back():
    session = _Session(_rows(retired={"MAX_TENANT_COUNT"}))

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert "MAX_TENANT_COUNT" not in written
    assert len(session.writes) == len(ENV_IMPORT_KEYS) - 1


def test_soft_deleted_row_does_not_block_its_active_seed_row():
    rows = _rows() + [_row("MAX_TENANT_COUNT", delete_flag="Y")]
    session = _Session(rows)

    written = _import(session, {"MAX_TENANT_COUNT": "500"})

    assert written["MAX_TENANT_COUNT"] == 500
    assert all(sql.startswith("UPDATE") for sql, _ in session.writes)


def test_only_the_batch_list_is_selected():
    session = _Session(_rows())

    _import(session, {})

    assert session.executions[3][1] == {"keys": list(ENV_IMPORT_KEYS)}


def test_batch_list_matches_the_managed_catalog():
    assert set(ENV_IMPORT_KEYS) == set(DEFAULT_CATALOG.defaults)
    assert len(ENV_IMPORT_KEYS) == len(set(ENV_IMPORT_KEYS))


def test_batch_list_excludes_retired_and_non_scalar_keys():
    assert "MAX_SUPER_ADMIN_COUNT" not in ENV_IMPORT_KEYS
    assert RESOURCE_DENYLIST_KEY not in ENV_IMPORT_KEYS


def test_new_batch_key_is_inserted_when_the_table_has_no_row():
    key = "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS"
    session = _Session(_rows(missing={key}))

    written = _import(session, {key: "1200"})

    assert written[key] == 1200.0
    inserts = [sql for sql, _ in session.writes if sql.startswith("INSERT")]
    assert len(inserts) == 1


def test_invalid_environment_value_falls_back_to_the_default():
    session = _Session(_rows())

    written = _import(session, {"MAX_TENANT_COUNT": "0", "MAX_USERS_PER_TENANT": "20"})

    assert written["MAX_TENANT_COUNT"] == DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]
    assert written["MAX_USERS_PER_TENANT"] == 20


def test_non_numeric_value_falls_back_to_the_default():
    session = _Session(_rows())

    written = _import(
        session, {"MCP_REQUEST_TIMEOUT_SECONDS": "not-a-number", "MAX_TENANT_COUNT": "500"}
    )

    assert written["MCP_REQUEST_TIMEOUT_SECONDS"] == 10
    assert written["MAX_TENANT_COUNT"] == 500


@pytest.mark.parametrize("raw_value", ["nan", "inf", "-inf"])
def test_non_finite_values_fall_back_to_the_default(raw_value):
    session = _Session(_rows())

    written = _import(session, {"MCP_REQUEST_TIMEOUT_SECONDS": raw_value})

    assert written["MCP_REQUEST_TIMEOUT_SECONDS"] == DEFAULT_CATALOG.defaults[
        "MCP_REQUEST_TIMEOUT_SECONDS"
    ]


def test_conflicting_mmr_environment_values_are_capped_to_the_candidate(caplog):
    session = _Session(_rows())

    with caplog.at_level("WARNING"):
        written = _import(
            session,
            {"MMR_CANDIDATE_TOP_K": "10", "MMR_FINAL_TOP_K": "20"},
        )

    assert written["MMR_CANDIDATE_TOP_K"] == 10
    assert written["MMR_FINAL_TOP_K"] == 10
    assert "Adjusted conflicting environment values for MMR_FINAL_TOP_K" in caplog.text


def test_smaller_mmr_candidate_from_environment_caps_the_default_final():
    session = _Session(_rows())

    written = _import(session, {"MMR_CANDIDATE_TOP_K": "3"})

    assert written["MMR_CANDIDATE_TOP_K"] == 3
    assert written["MMR_FINAL_TOP_K"] == 3


def test_page_saved_mmr_candidate_wins_over_a_larger_environment_final():
    session = _Session(
        _rows(
            page_saved={"MMR_CANDIDATE_TOP_K"},
            values={"MMR_CANDIDATE_TOP_K": 3},
        )
    )

    written = _import(session, {"MMR_FINAL_TOP_K": "20"})

    assert "MMR_CANDIDATE_TOP_K" not in written
    assert written["MMR_FINAL_TOP_K"] == 3


def test_page_saved_mmr_final_wins_over_a_smaller_environment_candidate():
    session = _Session(
        _rows(
            page_saved={"MMR_FINAL_TOP_K"},
            values={"MMR_FINAL_TOP_K": 12},
        )
    )

    written = _import(session, {"MMR_CANDIDATE_TOP_K": "8"})

    assert "MMR_FINAL_TOP_K" not in written
    assert written["MMR_CANDIDATE_TOP_K"] == 12


def test_existing_valid_mmr_candidate_is_kept_when_the_environment_would_conflict():
    session = _Session(
        _rows(
            page_saved={"MMR_FINAL_TOP_K"},
            values={
                "MMR_CANDIDATE_TOP_K": 15,
                "MMR_FINAL_TOP_K": 12,
            },
        )
    )

    written = _import(session, {"MMR_CANDIDATE_TOP_K": "8"})

    assert written["MMR_CANDIDATE_TOP_K"] == 15
    assert "MMR_FINAL_TOP_K" not in written


def test_decimal_value_for_an_integer_key_falls_back_to_the_default():
    session = _Session(_rows())

    written = _import(session, {"MAX_TENANT_COUNT": "1.5", "MAX_USERS_PER_TENANT": "20"})

    assert written["MAX_TENANT_COUNT"] == DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]
    assert written["MAX_USERS_PER_TENANT"] == 20


def test_invalid_value_warning_names_the_key_without_the_raw_value(caplog):
    session = _Session(_rows())

    with caplog.at_level("WARNING"):
        _import(session, {"MAX_TENANT_COUNT": "secret-looking-value"})

    assert "MAX_TENANT_COUNT" in caplog.text
    assert "secret-looking-value" not in caplog.text


def test_blank_environment_value_is_unset_and_not_reported_as_invalid(caplog):
    session = _Session(_rows())

    with caplog.at_level("WARNING"):
        written = _import(
            session, {"MAX_TENANT_COUNT": "   ", "LLM_INCLUDE_LOGPROBS": ""}
        )

    assert written["MAX_TENANT_COUNT"] == DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]
    assert written["LLM_INCLUDE_LOGPROBS"] is False
    assert caplog.text == ""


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
    from infrastructure.system_configuration.env_import import environment_value

    with _environment({"LLM_INCLUDE_LOGPROBS": raw_value}):
        assert environment_value("LLM_INCLUDE_LOGPROBS") is expected


@pytest.mark.parametrize("key", ["HIDE_HOME_PAGE", "TAG_DOCUMENT_PROJECTION_ENABLED"])
@pytest.mark.parametrize(
    "raw_value,expected",
    [
        ("true", True),
        ("TRUE", True),
        ("1", True),
        ("yes", True),
        ("on", True),
        ("0", False),
        ("false", False),
        ("maybe", False),
    ],
)
def test_visibility_flags_preserve_the_extended_environment_semantics(
    key, raw_value, expected
):
    from infrastructure.system_configuration.env_import import environment_value

    with _environment({key: raw_value}):
        assert environment_value(key) is expected


def test_number_kind_accepts_decimals():
    session = _Session(_rows())

    written = _import(session, {"MCP_REQUEST_TIMEOUT_SECONDS": "2.5"})

    assert written["MCP_REQUEST_TIMEOUT_SECONDS"] == 2.5


def test_unmanaged_environment_variables_are_ignored():
    session = _Session(_rows())

    written = _import(session, {"MAX_SUPER_ADMIN_COUNT": "7"})

    assert "MAX_SUPER_ADMIN_COUNT" not in written


def test_values_are_written_as_json_scalars():
    session = _Session(_rows())

    _import(
        session,
        {"LLM_INCLUDE_LOGPROBS": "true", "MCP_REQUEST_TIMEOUT_SECONDS": "2.5"},
    )

    parameters = {item["key"]: item["value"] for _, item in session.writes}
    assert parameters["LLM_INCLUDE_LOGPROBS"] == "true"
    assert parameters["MCP_REQUEST_TIMEOUT_SECONDS"] == "2.5"
    assert parameters["MAX_TENANT_COUNT"] == "100"


def test_insert_uses_a_transaction_create_time_and_a_clock_update_time():
    from infrastructure.system_configuration.env_import import INSERT_ROW_SQL

    assert "transaction_timestamp()" in INSERT_ROW_SQL
    assert "clock_timestamp()" in INSERT_ROW_SQL
    assert "'system', 'system', 'N'" in INSERT_ROW_SQL


def test_update_bumps_only_the_update_time():
    from infrastructure.system_configuration.env_import import UPDATE_ROW_SQL

    assert "update_time = clock_timestamp()" in UPDATE_ROW_SQL
    assert "create_time" not in UPDATE_ROW_SQL
    assert "delete_flag = 'N'" in UPDATE_ROW_SQL


def test_no_write_statement_when_every_row_is_owned_by_the_page():
    session = _Session(_rows(page_saved=set(ENV_IMPORT_KEYS)))

    assert _import(session, {"MAX_TENANT_COUNT": "500"}) == {}
    assert session.writes == []


def test_environment_value_returns_the_default_for_an_unset_key():
    from infrastructure.system_configuration.env_import import environment_value

    with _environment({}):
        assert environment_value("MAX_TENANT_COUNT") == 100


def test_a_write_failure_propagates_so_the_transaction_rolls_back():
    class _FailingSession(_Session):
        def execute(self, statement, parameters=None):
            if str(statement).startswith("UPDATE"):
                raise RuntimeError("write failed")
            return super().execute(statement, parameters)

    session = _FailingSession(_rows())

    with pytest.raises(RuntimeError, match="write failed"):
        _import(session, {"MAX_TENANT_COUNT": "500"})
