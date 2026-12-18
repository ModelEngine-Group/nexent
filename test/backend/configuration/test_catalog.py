# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit contracts for the frozen system configuration catalog."""

from dataclasses import FrozenInstanceError

import pytest

EXPECTED_DEFAULTS = {
    "MAX_TENANT_COUNT": 100,
    "MAX_USERS_PER_TENANT": 10000,
    "MAX_GROUPS_PER_TENANT": 1000,
    "MAX_GROUP_MEMBERS": 1000,
    "MAX_ADMINS_PER_TENANT": 1000,
    "MAX_KNOWLEDGE_BASES_PER_TENANT": 10000,
    "MAX_KNOWLEDGE_BASES_PER_USER": 10,
    "MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER": 1000,
    "MAX_KNOWLEDGE_FILE_SIZE_MB": 100,
    "MAX_CONVERSATION_TURNS": 100,
    "MAX_CONVERSATIONS_PER_USER": 1000,
    "MAX_MCP_SERVICES_PER_TENANT": 1000,
    "MCP_REQUEST_TIMEOUT_SECONDS": 10,
    "MAX_EVALUATION_SET_FILE_SIZE_MB": 20,
    "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS": 60,
    "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS": 120,
    "LLM_INCLUDE_LOGPROBS": False,
    "MAX_SKILLS_PER_TENANT": 1000,
    "MAX_SKILL_UPLOAD_SIZE_MB": 10,
    "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": 5,
    "AGENT_AUTOMATION_MAX_CONCURRENT_RUNS": 2,
    "AGENT_AUTOMATION_LEASE_SECONDS": 120,
    "AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS": 30,
    "DREAMING_SCHEDULER_POLL_SECONDS": 5.0,
    "DREAMING_SCHEDULER_LEASE_SECONDS": 120.0,
    "DREAMING_SCHEDULER_MAX_CONCURRENCY": 1,
    "AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS": 1800,
    "AGENT_AUTOMATION_MIN_INTERVAL_SECONDS": 5,
    "DOCUMENT_DELETE_DRAIN_TIMEOUT_S": 30.0,
    "DOCUMENT_DELETE_RETRY_INTERVAL_S": 2.0,
    "NORTHBOUND_IDEMPOTENCY_TTL_SECONDS": 600,
    "MMR_LAMBDA": 0.7,
    "MMR_CANDIDATE_TOP_K": 10,
    "MMR_FINAL_TOP_K": 5,
    "MMR_DUPLICATE_THRESHOLD": 0.92,
    "MEMORY_TOKEN_BUDGET": 2000,
    "RECENCY_HALF_LIFE_DAYS": 14,
    "DREAMING_MAX_AGE_DAYS": 30,
    "DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS": 1.0,
    "HIDE_HOME_PAGE": True,
    "TAG_DOCUMENT_PROJECTION_ENABLED": True,
    "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS": 900.0,
}

RANGES = {
    "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": (1, 60),
    "AGENT_AUTOMATION_MAX_CONCURRENT_RUNS": (1, 16),
    "AGENT_AUTOMATION_LEASE_SECONDS": (30, 3600),
    "AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS": (5, 300),
    "DREAMING_SCHEDULER_POLL_SECONDS": (1.0, 60.0),
    "DREAMING_SCHEDULER_LEASE_SECONDS": (30.0, 3600.0),
    "DREAMING_SCHEDULER_MAX_CONCURRENCY": (1, 8),
    "AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS": (60, 7200),
    "AGENT_AUTOMATION_MIN_INTERVAL_SECONDS": (1, 3600),
    "DOCUMENT_DELETE_DRAIN_TIMEOUT_S": (1.0, 300.0),
    "DOCUMENT_DELETE_RETRY_INTERVAL_S": (0.2, 60.0),
    "NORTHBOUND_IDEMPOTENCY_TTL_SECONDS": (60, 86400),
    "MMR_LAMBDA": (0.0, 1.0),
    "MMR_CANDIDATE_TOP_K": (1, 200),
    "MMR_FINAL_TOP_K": (1, 200),
    "MMR_DUPLICATE_THRESHOLD": (0.0, 1.0),
    "MEMORY_TOKEN_BUDGET": (100, 16000),
    "RECENCY_HALF_LIFE_DAYS": (1, 365),
    "DREAMING_MAX_AGE_DAYS": (1, 365),
    "DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS": (0.1, 30.0),
    "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS": (10.0, 3600.0),
}


def _catalog():
    from infrastructure.system_configuration.catalog import DEFAULT_CATALOG

    return DEFAULT_CATALOG


def _validation_error():
    from infrastructure.system_configuration.catalog import ConfigurationValidationError

    return ConfigurationValidationError


def test_catalog_contains_exact_frozen_defaults():
    catalog = _catalog()

    assert set(catalog.defaults) == set(EXPECTED_DEFAULTS)
    assert len(catalog.definitions) == 42
    assert catalog.defaults == EXPECTED_DEFAULTS
    assert all(item.recommendation_rule is None for item in catalog.definitions)


def test_snapshot_is_named_typed_and_immutable():
    snapshot = _catalog().build_snapshot(EXPECTED_DEFAULTS)

    assert snapshot.get("MAX_TENANT_COUNT") == 100
    assert snapshot.get("LLM_INCLUDE_LOGPROBS") is False
    assert snapshot.to_dict() == EXPECTED_DEFAULTS
    with pytest.raises(FrozenInstanceError):
        snapshot.values = {}
    with pytest.raises(TypeError):
        snapshot.values["MAX_TENANT_COUNT"] = 5


@pytest.mark.parametrize("value", [True, 0, -1, 1.5, "2", None, [], {}])
def test_positive_integers_reject_invalid_values(value):
    with pytest.raises(_validation_error()):
        _catalog().build_snapshot({**EXPECTED_DEFAULTS, "MAX_TENANT_COUNT": value})


@pytest.mark.parametrize("value", [True, 0, -1, 1.5, "1000", None])
def test_group_member_limit_rejects_values_that_are_not_positive_integers(value):
    """The member limit shares the validation of every integer setting."""
    with pytest.raises(_validation_error(), match="MAX_GROUP_MEMBERS"):
        _catalog().build_snapshot({**EXPECTED_DEFAULTS, "MAX_GROUP_MEMBERS": value})


def test_group_member_limit_is_a_tenant_setting_with_its_own_copy():
    definition = _catalog().definition("MAX_GROUP_MEMBERS")

    assert (definition.kind, definition.group, definition.default) == ("integer", "tenant", 1000)
    assert definition.effect_key == "systemConfig.effect.addGroupMember"
    assert definition.unit_key == "systemConfig.unit.user"
    assert definition.label_key == "systemConfig.param.MAX_GROUP_MEMBERS.label"
    assert definition.description_key == "systemConfig.param.MAX_GROUP_MEMBERS.desc"


@pytest.mark.parametrize("value", [True, 0, -1, float("nan"), float("inf"), "2", None])
def test_positive_numbers_reject_invalid_values(value):
    with pytest.raises(_validation_error()):
        _catalog().build_snapshot(
            {**EXPECTED_DEFAULTS, "MCP_REQUEST_TIMEOUT_SECONDS": value}
        )


@pytest.mark.parametrize("value", [0.5, 1, 2.5])
def test_positive_numbers_accept_finite_values(value):
    snapshot = _catalog().build_snapshot(
        {**EXPECTED_DEFAULTS, "MCP_REQUEST_TIMEOUT_SECONDS": value}
    )

    assert snapshot.get("MCP_REQUEST_TIMEOUT_SECONDS") == value


@pytest.mark.parametrize("value", [0, 1, "true", None])
def test_boolean_rejects_non_boolean_values(value):
    with pytest.raises(_validation_error()):
        _catalog().build_snapshot({**EXPECTED_DEFAULTS, "LLM_INCLUDE_LOGPROBS": value})


def test_missing_keys_do_not_fall_back_to_environment(monkeypatch):
    monkeypatch.setenv("MAX_TENANT_COUNT", "999")
    values = dict(EXPECTED_DEFAULTS)
    del values["MAX_TENANT_COUNT"]

    with pytest.raises(_validation_error(), match="MAX_TENANT_COUNT"):
        _catalog().build_snapshot(values)


def test_unknown_and_unmanaged_keys_are_rejected():
    with pytest.raises(_validation_error(), match="UNKNOWN"):
        _catalog().validate_changes(EXPECTED_DEFAULTS, {"UNKNOWN": 1})
    with pytest.raises(_validation_error(), match="MAX_AGENTS_PER_TENANT"):
        _catalog().validate_changes(EXPECTED_DEFAULTS, {"MAX_AGENTS_PER_TENANT": 1})


def test_changes_are_validated_against_the_merged_snapshot():
    snapshot = _catalog().validate_changes(
        EXPECTED_DEFAULTS,
        {"MAX_TENANT_COUNT": 5, "LLM_INCLUDE_LOGPROBS": True},
    )

    assert snapshot.get("MAX_TENANT_COUNT") == 5
    assert snapshot.get("LLM_INCLUDE_LOGPROBS") is True
    assert snapshot.get("MAX_USERS_PER_TENANT") == 10000


def test_single_value_validation_follows_the_snapshot_rules():
    catalog = _catalog()

    assert catalog.validate_value("MAX_TENANT_COUNT", 5) == 5
    assert catalog.validate_value("MCP_REQUEST_TIMEOUT_SECONDS", 0.5) == 0.5
    assert catalog.validate_value("LLM_INCLUDE_LOGPROBS", True) is True


@pytest.mark.parametrize(
    "key,value",
    [
        ("MAX_TENANT_COUNT", 0),
        ("MAX_TENANT_COUNT", -3),
        ("MAX_TENANT_COUNT", 1.5),
        ("MCP_REQUEST_TIMEOUT_SECONDS", float("nan")),
        ("MCP_REQUEST_TIMEOUT_SECONDS", float("inf")),
        ("MCP_REQUEST_TIMEOUT_SECONDS", 0),
        ("LLM_INCLUDE_LOGPROBS", 1),
    ],
)
def test_single_value_validation_rejects_invalid_values(key, value):
    with pytest.raises(_validation_error(), match=key):
        _catalog().validate_value(key, value)


def test_single_value_validation_rejects_an_unmanaged_key():
    with pytest.raises(_validation_error(), match="UNKNOWN"):
        _catalog().validate_value("UNKNOWN", 1)


def test_numeric_ranges_match_the_reviewed_catalog_contract():
    catalog = _catalog()

    assert {
        item.key: (item.minimum, item.maximum)
        for item in catalog.definitions
        if item.minimum is not None or item.maximum is not None
    } == RANGES


@pytest.mark.parametrize(("key", "bounds"), RANGES.items())
def test_numeric_ranges_accept_both_boundaries_and_reject_outside(key, bounds):
    low, high = bounds
    catalog = _catalog()

    assert catalog.validate_value(key, low) == low
    assert catalog.validate_value(key, high) == high
    with pytest.raises(_validation_error(), match=key):
        catalog.validate_value(key, low - 0.1 if isinstance(low, float) else low - 1)
    with pytest.raises(_validation_error(), match=key):
        catalog.validate_value(key, high + 0.1 if isinstance(high, float) else high + 1)


@pytest.mark.parametrize("key", RANGES)
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_numeric_settings_reject_non_finite_values(key, value):
    with pytest.raises(_validation_error(), match=key):
        _catalog().validate_value(key, value)


@pytest.mark.parametrize(
    "key",
    ["HIDE_HOME_PAGE", "TAG_DOCUMENT_PROJECTION_ENABLED"],
)
@pytest.mark.parametrize("value", [0, 1, "true", None])
def test_new_boolean_settings_reject_non_boolean_values(key, value):
    with pytest.raises(_validation_error(), match=key):
        _catalog().validate_value(key, value)


def test_mmr_final_top_k_cannot_exceed_candidate_top_k():
    with pytest.raises(_validation_error(), match="MMR_FINAL_TOP_K"):
        _catalog().validate_changes(
            EXPECTED_DEFAULTS,
            {"MMR_CANDIDATE_TOP_K": 5, "MMR_FINAL_TOP_K": 6},
        )

    snapshot = _catalog().validate_changes(
        EXPECTED_DEFAULTS,
        {"MMR_CANDIDATE_TOP_K": 6, "MMR_FINAL_TOP_K": 6},
    )

    assert snapshot.get("MMR_CANDIDATE_TOP_K") == 6
    assert snapshot.get("MMR_FINAL_TOP_K") == 6
