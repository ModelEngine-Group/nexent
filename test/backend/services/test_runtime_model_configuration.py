# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management legacy commands keep the same resolved outlet format and revision rules."""

from unittest.mock import Mock

import pytest

from contracts.errors.exceptions import ModelOutletValidationError
from infrastructure.rdb import model_records as model_records, outlets
from nexent.core.model_service.compatibility.legacy_outlet import build_legacy_outlet_snapshot
from nexent.core.model_service.profiles.outlet_storage import encode_resolved_model_profile
from nexent.core.model_service.registry import model_service_references
from management.services.model import configuration


def row(**changes):
    return {"model_id": 42, "tenant_id": "tenant", "model_type": "llm", "model_name": "custom-model",
            "model_factory": "custom", "base_url": "https://custom.invalid/v1", "display_name": "chosen",
            "temperature": 0, "extra_params": {"enable_thinking": False}, "max_output_tokens": 8192, **changes}


def test_management_create_persists_resolved_llm_without_legacy_row(monkeypatch):
    create = Mock(return_value=43)
    old = Mock(side_effect=AssertionError("LLM must not use legacy storage"))
    monkeypatch.setattr(outlets, "create_resolved_model_record", create)
    monkeypatch.setattr(configuration, "create_model_record", old)
    monkeypatch.setattr("infrastructure.model_catalog_loader.resolve_reasoning_capability", Mock(return_value=None))
    assert configuration.create_model_configuration(row(api_key="runtime-secret"), "owner", "tenant") == 43
    profile, user_id, tenant_id = create.call_args.args
    assert (user_id, tenant_id) == ("owner", "tenant")
    assert profile.outlet_id is None and profile.identity.tenant_id == "tenant"
    assert profile.parameter_values["temperature"] == 0 and profile.parameter_values["enable_thinking"] is False
    assert "migration" not in profile.provenance.provider_metadata
    assert "runtime-secret" not in profile.model_dump_json()
    assert create.call_args.kwargs["api_key"] == "runtime-secret"
    old.assert_not_called()


def test_management_update_uses_saved_rules_and_revision_without_replacing_credentials(monkeypatch):
    profile = build_legacy_outlet_snapshot(row(), legacy_capability=None, migrated_at="controlled-time")
    record = encode_resolved_model_profile(profile, registered_references=model_service_references())
    record.update(api_key="keep-secret", http_headers={"X-Workspace": "workspace"})
    lookup = Mock(return_value=record)
    update = Mock(return_value=2)
    monkeypatch.setattr(configuration, "get_model_by_model_id", lookup)
    monkeypatch.setattr(model_records, "get_model_by_model_id", lookup)
    monkeypatch.setattr(outlets, "get_resolved_model_record", Mock(return_value=profile))
    monkeypatch.setattr(outlets, "update_resolved_model_record", update)
    monkeypatch.setattr(outlets, "has_model_outlet_credential", Mock(return_value=True))
    result = configuration.update_model_configuration(42, {"temperature": 0.3}, "owner", "tenant")
    proposed, expected_revision, user_id, tenant_id = update.call_args.args
    assert (expected_revision, user_id, tenant_id) == (1, "owner", "tenant")
    assert proposed.parameter_values["temperature"] == 0.3
    assert "api_key" not in update.call_args.kwargs and "http_headers" not in update.call_args.kwargs
    assert result["config_revision"] == 2 and result["http_header_names"] == ["X-Workspace"]


def test_management_update_missing_tenant_model_cannot_write(monkeypatch):
    lookup = Mock(return_value=None)
    old = Mock()
    monkeypatch.setattr(configuration, "get_model_by_model_id", lookup)
    monkeypatch.setattr(configuration, "update_model_record", old)
    with pytest.raises(LookupError, match="MODEL_OUTLET_NOT_FOUND"):
        configuration.update_model_configuration(42, {"display_name": "renamed"}, "owner", "tenant")
    lookup.assert_called_once_with(42, tenant_id="tenant")
    old.assert_not_called()


def test_management_non_llm_configuration_keeps_existing_storage(monkeypatch):
    create, update = Mock(return_value=True), Mock(return_value=True)
    monkeypatch.setattr(configuration, "create_model_record", create)
    monkeypatch.setattr(configuration, "update_model_record", update)
    monkeypatch.setattr(configuration, "get_model_by_model_id", Mock(return_value={"model_type": "embedding"}))
    data = {"model_type": "embedding", "display_name": "vectors"}
    assert configuration.create_model_configuration(data, "owner", "tenant") is True
    assert configuration.update_model_configuration(42, {"display_name": "renamed"}, "owner", "tenant") is True
    create.assert_called_once_with(data, "owner", "tenant")
    update.assert_called_once_with(42, {"display_name": "renamed"}, "owner", "tenant")


def _saved_outlet_row(**overrides):
    profile = build_legacy_outlet_snapshot(row(**overrides), legacy_capability=None, migrated_at="controlled-time")
    record = encode_resolved_model_profile(profile, registered_references=model_service_references())
    return profile, record


def _patch_outlet_writer(monkeypatch, profile, record):
    lookup = Mock(return_value=record)
    update = Mock(return_value=2)
    monkeypatch.setattr(configuration, "get_model_by_model_id", lookup)
    monkeypatch.setattr(model_records, "get_model_by_model_id", lookup)
    monkeypatch.setattr(outlets, "get_resolved_model_record", Mock(return_value=profile))
    monkeypatch.setattr(outlets, "update_resolved_model_record", update)
    monkeypatch.setattr(outlets, "has_model_outlet_credential", Mock(return_value=True))
    return update


def test_management_update_translates_legacy_max_tokens_alias(monkeypatch):
    # Regression: #4336 removed the ModelConfig alias backfill, so a V1 update
    # carrying only max_tokens produced parameter_values={"max_output_tokens":
    # None} and the outlet rejected it (PARAMETER_VALUE_INVALID -> 409).
    profile, record = _saved_outlet_row()
    update = _patch_outlet_writer(monkeypatch, profile, record)
    result = configuration.update_model_configuration(42, {"max_tokens": 4096}, "owner", "tenant")
    proposed, expected_revision, user_id, tenant_id = update.call_args.args
    assert (expected_revision, user_id, tenant_id) == (1, "owner", "tenant")
    assert proposed.parameter_values["max_output_tokens"] == 4096
    assert result["config_revision"] == 2


@pytest.mark.parametrize("context_window,output_limit", [(8192, 2048), (16384, 2048), (32768, 8192), (131072, 2048)])
def test_management_update_context_sized_legacy_alias_preserves_output_budget(monkeypatch, context_window, output_limit):
    profile, record = _saved_outlet_row(context_window_tokens=context_window, max_output_tokens=output_limit)
    update = _patch_outlet_writer(monkeypatch, profile, record)
    result = configuration.update_model_configuration(
        42, {"max_tokens": context_window, "temperature": 0.3}, "owner", "tenant"
    )
    proposed = update.call_args.args[0]
    assert proposed.parameter_values["temperature"] == 0.3
    assert proposed.parameter_values["max_output_tokens"] == output_limit
    assert proposed.capabilities.context.output_limit == output_limit
    assert proposed.capabilities.context.combined_window == context_window
    assert result["config_revision"] == 2


def test_management_update_large_legacy_output_budget(monkeypatch):
    profile, record = _saved_outlet_row(context_window_tokens=131072, max_output_tokens=65536)
    update = _patch_outlet_writer(monkeypatch, profile, record)
    configuration.update_model_configuration(42, {"max_tokens": 2048}, "owner", "tenant")
    profile = update.call_args.args[0]
    assert profile.parameter_values["max_output_tokens"] == 2048
    update = _patch_outlet_writer(monkeypatch, profile, record)

    configuration.update_model_configuration(42, {"max_tokens": 65536}, "owner", "tenant")

    proposed = update.call_args.args[0]
    assert proposed.parameter_values["max_output_tokens"] == 65536
    assert proposed.capabilities.context.combined_window == 131072


def test_management_update_legacy_output_above_saved_cap_is_rejected(monkeypatch):
    profile, record = _saved_outlet_row(context_window_tokens=131072, max_output_tokens=2048)
    update = _patch_outlet_writer(monkeypatch, profile, record)

    with pytest.raises(ModelOutletValidationError) as error:
        configuration.update_model_configuration(42, {"max_tokens": 65536}, "owner", "tenant")

    assert error.value.category == "PARAMETER_LIMIT_EXCEEDED"
    update.assert_not_called()


def test_management_update_explicit_output_limit_wins_over_legacy_alias(monkeypatch):
    # When both fields are sent, the explicit max_output_tokens is the value;
    # the alias only fills the gap when the explicit field is absent.
    profile, record = _saved_outlet_row()
    update = _patch_outlet_writer(monkeypatch, profile, record)
    configuration.update_model_configuration(42, {"max_tokens": 131072, "max_output_tokens": 2048}, "owner", "tenant")
    proposed = update.call_args.args[0]
    assert proposed.parameter_values["max_output_tokens"] == 2048
    assert proposed.capabilities.context.output_limit == 2048
