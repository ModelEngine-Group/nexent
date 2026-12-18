# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""One-time upgrade import of managed values that the environment already changed."""

import json
import logging
import os

from infrastructure.system_configuration.catalog import (
    DEFAULT_CATALOG,
    ConfigurationValidationError,
    ConfigValue,
)
from infrastructure.system_configuration.repository import CONFIGURATION_LOCK_NAME
from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

SEED_ACTOR = "system"

# Managed keys already moved from the environment to the configuration page.
# Append the keys of every new batch here. A key imported once is never read
# again, because its row is no longer an untouched seed row.
ENV_IMPORT_KEYS = (
    "MAX_TENANT_COUNT",
    "MAX_USERS_PER_TENANT",
    "MAX_GROUPS_PER_TENANT",
    "MAX_GROUP_MEMBERS",
    "MAX_ADMINS_PER_TENANT",
    "MAX_KNOWLEDGE_BASES_PER_TENANT",
    "MAX_KNOWLEDGE_BASES_PER_USER",
    "MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER",
    "MAX_KNOWLEDGE_FILE_SIZE_MB",
    "MAX_CONVERSATION_TURNS",
    "MAX_CONVERSATIONS_PER_USER",
    "MAX_MCP_SERVICES_PER_TENANT",
    "MCP_REQUEST_TIMEOUT_SECONDS",
    "MAX_EVALUATION_SET_FILE_SIZE_MB",
    "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS",
    "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS",
    "LLM_INCLUDE_LOGPROBS",
    "MAX_SKILLS_PER_TENANT",
    "MAX_SKILL_UPLOAD_SIZE_MB",
    "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS",
    "AGENT_AUTOMATION_MAX_CONCURRENT_RUNS",
    "AGENT_AUTOMATION_LEASE_SECONDS",
    "AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS",
    "DREAMING_SCHEDULER_POLL_SECONDS",
    "DREAMING_SCHEDULER_LEASE_SECONDS",
    "DREAMING_SCHEDULER_MAX_CONCURRENCY",
    "AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS",
    "AGENT_AUTOMATION_MIN_INTERVAL_SECONDS",
    "DOCUMENT_DELETE_DRAIN_TIMEOUT_S",
    "DOCUMENT_DELETE_RETRY_INTERVAL_S",
    "NORTHBOUND_IDEMPOTENCY_TTL_SECONDS",
    "MMR_LAMBDA",
    "MMR_CANDIDATE_TOP_K",
    "MMR_FINAL_TOP_K",
    "MMR_DUPLICATE_THRESHOLD",
    "MEMORY_TOKEN_BUDGET",
    "RECENCY_HALF_LIFE_DAYS",
    "DREAMING_MAX_AGE_DAYS",
    "DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS",
    "HIDE_HOME_PAGE",
    "TAG_DOCUMENT_PROJECTION_ENABLED",
    "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS",
)

CREATE_SCHEMA_SQL = "CREATE SCHEMA IF NOT EXISTS nexent"

_STRICT_TRUE_BOOLEAN_KEYS = frozenset({"LLM_INCLUDE_LOGPROBS"})
_EXTENDED_TRUE_VALUES = frozenset({"true", "1", "yes", "on"})

# The import runs before the SQL migrations, so on a fresh install it owns the
# table. This DDL is copied verbatim from the historical seed migration; the
# later CREATE TABLE IF NOT EXISTS and WHERE NOT EXISTS seed then do nothing.
CREATE_TABLE_SQL = """CREATE TABLE IF NOT EXISTS nexent.sys_configuration_t (
    configuration_id SERIAL PRIMARY KEY,
    configuration_key VARCHAR(100) NOT NULL,
    configuration_value JSONB NOT NULL,
    created_by VARCHAR(100) NOT NULL,
    create_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(100) NOT NULL,
    update_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N',
    CONSTRAINT ck_sys_configuration_scalar
        CHECK (jsonb_typeof(configuration_value) IN ('number', 'boolean')),
    CONSTRAINT ck_sys_configuration_delete_flag
        CHECK (delete_flag IN ('N', 'Y'))
)
"""

STORED_ROWS_SQL = (
    "SELECT configuration_key, configuration_value, updated_by, create_time, "
    "update_time, delete_flag "
    "FROM nexent.sys_configuration_t "
    "WHERE configuration_key = ANY(:keys)"
)

# transaction_timestamp() is frozen at the start of the transaction while
# clock_timestamp() is the real time of the write, so an imported row always
# ends up with update_time later than create_time and is never imported twice.
INSERT_ROW_SQL = (
    "INSERT INTO nexent.sys_configuration_t "
    "(configuration_key, configuration_value, created_by, updated_by, delete_flag, "
    "create_time, update_time) "
    "VALUES (:key, CAST(:value AS jsonb), 'system', 'system', 'N', "
    "transaction_timestamp(), clock_timestamp())"
)

UPDATE_ROW_SQL = (
    "UPDATE nexent.sys_configuration_t "
    "SET configuration_value = CAST(:value AS jsonb), "
    "updated_by = 'system', update_time = clock_timestamp() "
    "WHERE configuration_key = :key AND delete_flag = 'N'"
)

_MMR_CANDIDATE_KEY = "MMR_CANDIDATE_TOP_K"
_MMR_FINAL_KEY = "MMR_FINAL_TOP_K"
_MMR_CROSS_FIELD_KEYS = (_MMR_CANDIDATE_KEY, _MMR_FINAL_KEY)


def _parse_environment_value(key: str, raw_value: str) -> ConfigValue:
    """Parse one environment value with the kind and range declared by the catalog."""
    kind = DEFAULT_CATALOG.definition(key).kind
    if kind == "boolean":
        # Preserve each flag's historical parser. LLM_INCLUDE_LOGPROBS only
        # accepted 'true'; the newer visibility flags also accepted common
        # truthy spellings before they became managed settings.
        if key in _STRICT_TRUE_BOOLEAN_KEYS:
            return raw_value.lower() == "true"
        return raw_value.lower() in _EXTENDED_TRUE_VALUES
    try:
        parsed = int(raw_value) if kind == "integer" else float(raw_value)
    except ValueError as error:
        raise ConfigurationValidationError(
            f"{key} must be a positive integer"
            if kind == "integer"
            else f"{key} must be a finite positive number"
        ) from error
    return DEFAULT_CATALOG.validate_value(key, parsed)


def environment_value(key: str) -> ConfigValue:
    """Return the value the environment set, or the built-in default.

    An unset, blank or invalid value falls back to the default. An invalid value
    is reported for its own key only, without echoing the raw environment value.
    """
    raw_value = os.environ.get(key)
    if raw_value is not None and raw_value.strip():
        try:
            return _parse_environment_value(key, raw_value)
        except ConfigurationValidationError as error:
            logger.warning(
                "Ignoring the environment value of %s: %s; the built-in default is used",
                key,
                error,
            )
    return DEFAULT_CATALOG.defaults[key]


def _stored_value(active, key):
    row = active.get(key)
    return (
        row.configuration_value
        if row is not None
        else DEFAULT_CATALOG.defaults[key]
    )


def _effective_cross_field_values(planned, active):
    return {
        key: planned[key]
        if key in planned
        else _stored_value(active, key)
        for key in _MMR_CROSS_FIELD_KEYS
    }


def _fallback_final_top_k(active, candidate_top_k):
    current = active.get(_MMR_FINAL_KEY)
    if current is not None and current.configuration_value <= candidate_top_k:
        return current.configuration_value
    default = DEFAULT_CATALOG.defaults[_MMR_FINAL_KEY]
    return min(default, candidate_top_k)


def _fallback_candidate_top_k(active, final_top_k):
    current = active.get(_MMR_CANDIDATE_KEY)
    if current is not None and current.configuration_value >= final_top_k:
        return current.configuration_value
    default = DEFAULT_CATALOG.defaults[_MMR_CANDIDATE_KEY]
    return max(default, final_top_k)


def _warn_cross_field(keys, error):
    if not keys:
        return
    logger.warning(
        "Ignoring conflicting environment values for %s: %s; "
        "the existing values are kept",
        ", ".join(keys),
        error,
    )


def _resolve_cross_field_conflicts(planned, active):
    importable = [key for key in _MMR_CROSS_FIELD_KEYS if key in planned]
    if not importable:
        return
    try:
        DEFAULT_CATALOG.validate_cross_field(
            _effective_cross_field_values(planned, active)
        )
        return
    except ConfigurationValidationError as error:
        conflict = error

    original = {key: planned[key] for key in importable}
    if _MMR_CANDIDATE_KEY in planned and _MMR_FINAL_KEY in planned:
        planned[_MMR_FINAL_KEY] = min(
            planned[_MMR_FINAL_KEY], planned[_MMR_CANDIDATE_KEY]
        )
    elif _MMR_FINAL_KEY in planned:
        candidate_top_k = _stored_value(active, _MMR_CANDIDATE_KEY)
        if planned[_MMR_FINAL_KEY] > candidate_top_k:
            planned[_MMR_FINAL_KEY] = _fallback_final_top_k(
                active, candidate_top_k
            )
    elif _MMR_CANDIDATE_KEY in planned:
        final_top_k = _stored_value(active, _MMR_FINAL_KEY)
        if planned[_MMR_CANDIDATE_KEY] < final_top_k:
            planned[_MMR_CANDIDATE_KEY] = _fallback_candidate_top_k(
                active, final_top_k
            )

    try:
        DEFAULT_CATALOG.validate_cross_field(
            _effective_cross_field_values(planned, active)
        )
    except ConfigurationValidationError as next_error:
        for key in importable:
            planned.pop(key, None)
        _warn_cross_field(importable, next_error)
        return

    changed = [key for key in importable if planned[key] != original[key]]
    if changed:
        logger.warning(
            "Adjusted conflicting environment values for %s: %s; "
            "MMR_FINAL_TOP_K must not exceed MMR_CANDIDATE_TOP_K",
            ", ".join(changed),
            conflict,
        )


def import_environment_values(session: Session) -> dict[str, ConfigValue]:
    """Write every not-yet-imported managed key once, before the SQL seed runs.

    A key is written only while its active row is still an untouched seed row,
    or while it has no row at all. A row the page already saved keeps its value,
    and a retired key is never brought back. Returns the values this run wrote.
    """
    # Share the writer lock with save_changes so racing starts cannot both
    # read an untouched key and write it twice.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_name))"),
        {"lock_name": CONFIGURATION_LOCK_NAME},
    )
    session.execute(text(CREATE_SCHEMA_SQL))
    session.execute(text(CREATE_TABLE_SQL))
    rows = session.execute(text(STORED_ROWS_SQL), {"keys": list(ENV_IMPORT_KEYS)}).all()
    active = {row.configuration_key: row for row in rows if row.delete_flag == "N"}
    known = {row.configuration_key for row in rows}

    planned: dict[str, ConfigValue] = {}
    statements: dict[str, str] = {}
    for key in ENV_IMPORT_KEYS:
        row = active.get(key)
        if row is None:
            if key in known:
                continue
            statement = INSERT_ROW_SQL
        elif (row.updated_by or SEED_ACTOR) != SEED_ACTOR or (
            row.update_time != row.create_time
        ):
            continue
        else:
            statement = UPDATE_ROW_SQL
        planned[key] = environment_value(key)
        statements[key] = statement

    _resolve_cross_field_conflicts(planned, active)

    written: dict[str, ConfigValue] = {}
    for key in ENV_IMPORT_KEYS:
        if key not in planned:
            continue
        value = planned[key]
        session.execute(
            text(statements[key]), {"key": key, "value": json.dumps(value)}
        )
        written[key] = value

    if written:
        logger.info(
            "Imported %d system configuration values before the SQL seed", len(written)
        )
    return written
