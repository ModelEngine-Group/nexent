# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Configuration and request validation at service boundaries."""

import pytest
from pydantic import ValidationError

from contracts.agent.automation import ScheduleTrigger
from contracts.model import catalog
from contracts.system import configuration as config, tag


@pytest.mark.parametrize("mode,rule,options", [
    ("ONCE", "AT", {"timezone": "Invalid/Region"}),
    ("ONCE", "AT", {"end_at": "2026-01-01T00:00:00Z"}),
    ("ONCE", "INTERVAL", {"interval_seconds": 10}),
    ("ONCE", "AT", {"cron_expr": "* * * * *"}),
    ("RECURRING", "AT", {}),
    ("RECURRING", "CRON", {}),
    ("RECURRING", "CRON", {"cron_expr": "* * * * *", "interval_seconds": 10}),
    ("RECURRING", "INTERVAL", {}),
    ("RECURRING", "INTERVAL", {"cron_expr": "* * * * *", "interval_seconds": 10}),
])
def test_invalid_schedule(mode, rule, options):
    with pytest.raises(ValidationError):
        ScheduleTrigger(mode=mode, rule_type=rule, start_at="2026-01-01T00:00:00Z", **options)


@pytest.mark.parametrize("rule,options", [("CRON", {"cron_expr": "* * * * *"}), ("INTERVAL", {"interval_seconds": 5})])
def test_repeating_schedule_allows_unbounded_runs(rule, options):
    schedule = ScheduleTrigger(mode="RECURRING", rule_type=rule, start_at="2026-01-01T00:00:00Z", **options)
    assert schedule.max_fire_count is None


def test_telemetry_explicit_values_override_parsed_headers():
    assert config._build_otlp_headers("key = a=b,invalid,Authorization=old", "new", "direct", "fallback", "p", "2") == {
        "key": "a=b", "Authorization": "new", "x-api-key": "direct",
        "Langsmith-Project": "p", "x-langfuse-ingestion-version": "2",
    }
    assert config._build_otlp_headers("", None, None, "fallback", None, None) == {"x-api-key": "fallback"}


def test_deployment_limits():
    assert config.parse_port("65535", "PORT", 80) == 65535
    with pytest.raises(ValueError, match="PORT"):
        config.parse_port("65536", "PORT", 80)
    with pytest.raises(ValueError, match="positive"):
        config._require_positive(0, "positive")
    with pytest.raises(ValueError, match="NEXENT_AGENT_CORE"):
        config.parse_agent_core("other")


@pytest.mark.parametrize("values", [[" "], ["Red", " Red "]])
def test_tag_initial_values_cannot_collapse(values):
    with pytest.raises(ValidationError):
        tag.TagDefinitionCreateRequest(definition_name="color", selection_mode="single_select", initial_values=values)


@pytest.mark.parametrize("schema,field", [
    (tag.TagValueCreateRequest, "display_value"), (tag.TagValueUpdateRequest, "display_value"),
    (tag.TagDefinitionUpdateRequest, "definition_name"),
])
def test_tag_text_rejects_only_spaces(schema, field):
    with pytest.raises(ValidationError):
        schema.model_validate({field: "  "})


def test_tag_filter_normalizes_resource_ids_and_preserves_order():
    assert tag.TagResourceFilterRequest(resource_ids=[" b", "a", "b "]).resource_ids == ["b", "a"]
    with pytest.raises(ValidationError):
        tag.TagResourceFilterRequest(resource_ids=["a", " "])
    assert tag.TagDefinitionUpdateRequest(definition_name=None).definition_name is None
    assert tag.TagDefinitionCreateRequest(definition_name="name", definition_key=None, selection_mode="no_value").definition_key is None
    with pytest.raises(ValidationError):
        tag.TagDefinitionCreateRequest(definition_name=" ", selection_mode="no_value")


def test_catalog_rejects_malformed_entries_without_losing_valid_siblings(tmp_path):
    path = tmp_path / "catalog.json"
    path.write_text("[]", encoding="utf8")
    assert catalog._safe_load_json(str(path)) == {}
    assert catalog._safe_load_json(str(tmp_path)) == {}
    assert catalog._normalize_provider(" ", {}) is None
    assert catalog._normalize_provider("p", []) is None
    assert catalog._normalize_provider_models("p", "", None, []) == {}
    assert catalog._normalize_provider_models("p", "", None, {" ": {}, "unknown": {}, "invalid": 1}) == {}
    assert catalog._raw_positive_int({"limit": "oops"}, "limit") is None
    assert catalog._raw_bool({"enabled": "YES"}, "enabled")
    assert catalog.get_model_profile("", "model") is None
