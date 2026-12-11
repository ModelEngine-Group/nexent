# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""AEU: one effective configuration for onboarding, editing, checking and save."""
from copy import deepcopy

import pytest
from pydantic import ValidationError

from contracts.errors.exceptions import ModelOutletConflictError, ModelOutletValidationError
from contracts.model import ModelOutletCreateRequest, ModelOutletPatchRequest, ModelProfilePreviewInput, ModelProfilePreviewRequest
from management.services.model import profiles as service
from nexent.core.model_service.adapters.openai_chat import OpenAIChatAdapter
from nexent.core.model_service.profiles.outlet_storage import decode_resolved_model_profile, encode_resolved_model_profile
from nexent.core.model_service.profiles.protocol_parameters import connectivity_request
from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile
from nexent.core.model_service.registry import model_service_references
from nexent.core.model_service.resource_conversion import ResourceRequestConverter
from test.sdk.core.model_service.resource_fixtures import resources


def draft(provider="alibaba-cn", **changes):
    catalog = service.get_model_profile_catalog()
    model = "alibaba/qwen3.7-plus"
    data = dict(selection_mode="manual", request_model_id="qwen3.7-plus",
        model_profile={"key": model, "revision": catalog.models[model].revision},
        provider_profile={"key": provider, "revision": catalog.providers[provider].revision} if provider else None,
        catalog_revision=catalog.revision, provider_info={"base_url": "https://gateway.invalid/v1"},
        parameter_values={"temperature": 0.7, "top_p": 1.0, "enable_thinking": True,
                          "reasoning_budget_tokens": 1024} if provider else {"temperature": 0.7})
    data.update(changes)
    return ModelProfilePreviewRequest(**data)


def saved(request=None):
    profile, _ = service.build_outlet_draft(request or draft(), "tenant")
    data = profile.model_dump(mode="json")
    data["outlet_id"] = 42
    data["connection"]["credential_ref"]["model_id"] = 42
    return ResolvedModelProfile.model_validate(data)


def selection(request):
    return {"catalog_revision": request.catalog_revision,
            "model_profile": request.model_profile, "provider_profile": request.provider_profile}


@pytest.mark.parametrize("enabled,status", [(True, "supported"), (False, "unsupported"), (None, "unknown")])
def test_custom_other_native_tool_setting_survives_storage_and_routes_the_wire_request(enabled, status):
    current = saved(draft(provider=None, model_profile=None, request_model_id="custom",
                          native_tool_call_supported=enabled))
    references = model_service_references()
    row = encode_resolved_model_profile(current, registered_references=references)
    assert row["native_tool_call_supported"] is enabled
    restored = decode_resolved_model_profile(row, registered_references=references)
    edited = service.apply_outlet_patch(restored, ModelOutletPatchRequest(expected_revision=1))
    assert edited.capabilities.tools.status == status
    for agent_native in (True, False):
        converted = ResourceRequestConverter(native=agent_native).convert(resources(), edited)
        body = OpenAIChatAdapter().prepare_http_request(converted.request, edited).json_body
        expected_native = agent_native and enabled is True
        assert converted.tool_protocol == ("native" if expected_native else "text_block")
        assert ("tools" in body) is expected_native


def test_custom_other_native_tool_edit_explicitly_disables_and_preserves_when_omitted():
    request = draft(provider=None, model_profile=None, request_model_id="custom",
                    native_tool_call_supported=True)
    current = saved(request)
    reselected = service.apply_outlet_patch(current, ModelOutletPatchRequest(
        expected_revision=1, profile_selection=selection(request), request_model_id="renamed-custom"))
    assert reselected.capabilities.tools.status == "supported"
    updated = service.apply_outlet_patch(reselected, ModelOutletPatchRequest(
        expected_revision=1, native_tool_call_supported=False))
    assert updated.capabilities.tools.status == "unsupported"


@pytest.mark.parametrize("known", ["model", "provider"])
def test_native_tool_override_cannot_replace_catalog_capabilities(known):
    request = (draft(provider=None) if known == "model" else
               draft(model_profile=None, request_model_id="custom", parameter_values={}))
    current = saved(request)
    for configure in (
        lambda: saved(request.model_copy(update={"native_tool_call_supported": True})),
        lambda: service.apply_outlet_patch(current, ModelOutletPatchRequest(
            expected_revision=1, native_tool_call_supported=False)),
    ):
        with pytest.raises(ModelOutletValidationError) as captured:
            configure()
        assert captured.value.category == "MODEL_PROFILE_CAPABILITY_LOCKED"


def test_native_tool_setting_rejects_non_boolean_json():
    with pytest.raises(ValidationError):
        ModelOutletPatchRequest.model_validate({"expected_revision": 1, "native_tool_call_supported": "false"})


def test_aeu_catalog_only_preview_matches_complete_configuration():
    request = draft(context_limits={})
    data = request.model_dump(exclude_unset=True)
    data["provider_info"]["base_url"] = ""
    data["request_model_id"] = ""
    data["display_name"] = ""
    incomplete = service.preview_model_profile(ModelProfilePreviewInput(**data), "tenant")
    complete = service.preview_model_profile(request, "tenant")
    for field in ("selected", "field_specs", "parameter_values", "capabilities"):
        assert incomplete[field] == complete[field]
    direct, _ = service.build_outlet_draft(request, "tenant")
    assert incomplete["capabilities"]["context"] == direct.capabilities.context.model_dump(mode="json")
    assert incomplete["capabilities"]["context"]["output_limit"] > 0
    explicit_clear = request.model_copy(update={"context_limits": request.context_limits.model_copy(update={"output_limit": None})})
    assert service.preview_model_profile(explicit_clear, "tenant")["capabilities"]["context"]["output_limit"] is None
    with pytest.raises(ValidationError):
        ModelOutletCreateRequest(**data)


def test_aeu_edit_preview_retains_frozen_rules_without_catalog(monkeypatch):
    profile = saved()
    monkeypatch.setattr(service, "_load_validation_outlet", lambda *_: (profile, "private", {}))
    monkeypatch.setattr(service, "get_model_profile_catalog", lambda: pytest.fail("No implicit catalog refresh"))
    patch = ModelOutletPatchRequest(expected_revision=1, parameter_values={"reasoning_budget_tokens": 512})
    preview = service.preview_outlet_patch(42, patch, "tenant")
    assert preview["field_specs"] == profile.parameter_rules
    assert preview["parameter_values"]["reasoning_budget_tokens"] == 512
    assert "private" not in str(preview)


def test_aeu_explicit_reselection_matches_create_and_preserves_identity():
    request = draft()
    old = saved(draft(provider=None))
    patch = ModelOutletPatchRequest(expected_revision=1, profile_selection=selection(request),
        parameter_values=request.parameter_values)
    changed = service.apply_outlet_patch(old, patch)
    created, _ = service.build_outlet_draft(request, "tenant")
    assert changed.parameter_rules == created.parameter_rules
    assert changed.parameter_values == created.parameter_values
    assert connectivity_request(changed)[3] == connectivity_request(created)[3]
    assert changed.outlet_id == old.outlet_id == 42
    assert changed.connection.credential_ref.model_id == 42
    assert changed.identity.tenant_id == "tenant"
    assert old.provider_key is None


def test_aeu_incompatible_values_are_reported_without_changing_saved_values():
    request = draft(provider=None, parameter_values={"temperature": 0.7, "enable_thinking": True, "reasoning_effort": "high"},
                    thinking_mode="effort", thinking_control="enable_thinking")
    old = saved(request)
    before = deepcopy(old.model_dump())
    replacement = draft()
    with pytest.raises(ModelOutletValidationError) as error:
        service.apply_outlet_patch(old, ModelOutletPatchRequest(expected_revision=1,
            profile_selection=selection(replacement)))
    assert error.value.path == "/reasoning_effort"
    assert old.model_dump() == before
    changed = service.apply_outlet_patch(old, ModelOutletPatchRequest(expected_revision=1,
        profile_selection=selection(replacement), delete_parameters=["reasoning_effort"],
        thinking_mode="budget_tokens", parameter_values={"enable_thinking": True, "reasoning_budget_tokens": 512}))
    assert "reasoning_effort" not in changed.parameter_values
    assert changed.parameter_values["reasoning_budget_tokens"] == 512


def test_aeu_reselection_rejects_stale_catalog():
    old = saved()
    picked = selection(draft())
    picked["catalog_revision"] = "stale"
    with pytest.raises(ModelOutletConflictError):
        service.apply_outlet_patch(old, ModelOutletPatchRequest(expected_revision=1, profile_selection=picked))


def test_aeu_saved_preview_rejects_stale_revision_and_wrong_tenant(monkeypatch):
    old = saved()
    def load(model_id, tenant):
        if model_id != 42 or tenant != "tenant":
            raise LookupError("MODEL_OUTLET_NOT_FOUND")
        return old, None, {}
    monkeypatch.setattr(service, "_load_validation_outlet", load)
    with pytest.raises(ModelOutletConflictError):
        service.preview_outlet_patch(42, ModelOutletPatchRequest(expected_revision=2), "tenant")
    with pytest.raises(LookupError):
        service.preview_outlet_patch(42, ModelOutletPatchRequest(expected_revision=1), "other")


def test_aeu_switch_to_custom_retains_registered_controls_as_manual_configuration():
    original = saved()
    request = draft(provider=None)
    changed = service.apply_outlet_patch(original, ModelOutletPatchRequest(expected_revision=1,
        profile_selection=selection(request), thinking_control="profile_default", thinking_mode="budget_tokens"))
    assert changed.provider_key is None
    assert changed.parameter_values["enable_thinking"] is True
    assert changed.parameter_values["reasoning_budget_tokens"] == 1024
    assert connectivity_request(original)[3] == connectivity_request(changed)[3]
    assert changed.provenance.provider_metadata["operator_thinking"]["preset"] == "enable_thinking"
    assert next(rule for rule in changed.parameter_rules if rule["key"] == "reasoning_budget_tokens")["source"]["ref"] == "operator_thinking_degree_v1"


def test_aeu_restore_frozen_defaults_preserves_fixed_values_and_explicit_zero(monkeypatch):
    profile = saved()
    data = profile.model_dump(mode="json")
    for rule in data["parameter_rules"]:
        if rule["key"] == "temperature":
            rule["default_value"] = 0
        if rule["key"] == "top_p":
            rule["fixed_value"] = 0.95
    data["parameter_values"].update(temperature=1.2, top_p=0.95)
    original = ResolvedModelProfile.model_validate(data)
    monkeypatch.setattr(service, "get_model_profile_catalog", lambda: pytest.fail("Reset must retain the saved version"))
    changed = service.apply_outlet_patch(original, ModelOutletPatchRequest(expected_revision=1, reset_parameters=True))
    assert changed.parameter_values["temperature"] == 0
    assert changed.parameter_values["top_p"] == 0.95
    assert original.parameter_values["temperature"] == 1.2
    assert changed.provenance.atomic_refs == original.provenance.atomic_refs
    with pytest.raises(ModelOutletValidationError):
        service.apply_outlet_patch(original, ModelOutletPatchRequest(expected_revision=1,
            reset_parameters=True, parameter_values={"top_p": 0.5}))
    with pytest.raises(ModelOutletValidationError):
        service.apply_outlet_patch(original, ModelOutletPatchRequest(expected_revision=1,
            reset_parameters=True, delete_parameters=["temperature"]))


@pytest.mark.parametrize("window,expected", [(100000, 100000), (250000, 180000)])
def test_hidden_input_limit_follows_window_edits_without_changing_original(window, expected):
    data = saved().model_dump(mode="json")
    data["capabilities"]["context"].update(combined_window=200000, input_limit=180000, output_limit=16000)
    original = ResolvedModelProfile.model_validate(data)
    changed = service.apply_outlet_patch(original, ModelOutletPatchRequest(expected_revision=1,
        context_limits={"combined_window": window, "output_limit": 16000}))
    assert changed.capabilities.context.input_limit == expected
    assert original.capabilities.context.input_limit == 180000


@pytest.mark.parametrize("renamed", [False, True])
@pytest.mark.parametrize("reviewed_revision", [None, 1])
def test_reselection_preserves_only_migration_history_from_old_metadata(renamed, reviewed_revision):
    request = draft(provider=None)
    data = saved(draft(provider=None)).model_dump(mode="json")
    migration = {"version": "legacy", "from_version": "2.5.0", "reviewed_revision": reviewed_revision,
                 "defaulted_fields": ["context"], "unbound_legacy_parameters": ["old_parameter"]}
    data["provenance"]["provider_metadata"].update(migration=deepcopy(migration), old_catalog_only="discard")
    original = ResolvedModelProfile.model_validate(data)
    changed = service.apply_outlet_patch(original, ModelOutletPatchRequest(expected_revision=1,
        profile_selection=selection(request), request_model_id="renamed-deployment" if renamed else None,
        parameter_values=request.parameter_values))
    assert changed.provenance.provider_metadata["migration"] == migration
    assert "old_catalog_only" not in changed.provenance.provider_metadata
    assert changed.provenance.atomic_refs.model == service.build_outlet_draft(request, "tenant")[0].provenance.atomic_refs.model
    changed.provenance.provider_metadata["migration"]["defaulted_fields"].append("new")
    assert original.provenance.provider_metadata["migration"] == migration


@pytest.mark.parametrize(("known_provider", "known_model"), [
    (True, True), (False, True), (True, False), (False, False),
])
def test_selected_provider_and_model_are_used_in_preview_create_edit_and_request(known_provider, known_model):
    request = draft(
        provider="alibaba-cn" if known_provider else None,
        provider_selection_mode="auto" if known_provider else "custom",
        selection_mode="auto" if known_model else "manual",
        provider_info={"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"},
        request_model_id="qwen3.7-plus" if known_model or not known_provider else "private-deployment",
        parameter_values={"enable_thinking": False} if known_provider and known_model else {},
    )
    if not known_model:
        request = request.model_copy(update={"model_profile": None})
    expected = {"provider": "alibaba-cn" if known_provider else None,
                "model": "alibaba/qwen3.7-plus" if known_model else None}
    assert service.preview_model_profile(request, "tenant")["selected"] == expected
    original = saved(request)
    references = model_service_references()
    restored = decode_resolved_model_profile(encode_resolved_model_profile(original,
                                            registered_references=references), registered_references=references)
    patch = ModelOutletPatchRequest(expected_revision=1, display_name="Edited",
        profile_selection={**selection(request), "provider_selection_mode": request.provider_selection_mode})
    edited = service.apply_outlet_patch(restored, patch)
    for effective in (original, restored, edited):
        assert effective.provider_key == expected["provider"]
        assert effective.model_profile_key == expected["model"]
        body = connectivity_request(effective)[3]
        assert body["model"] == request.request_model_id
        if known_provider and known_model:
            assert body["enable_thinking"] is False
        else:
            assert not {"enable_thinking", "thinking_budget", "reasoning_effort"} & body.keys()


def test_editor_switches_provider_policy_without_inheriting_vendor_bindings():
    hosted = draft()
    original = saved(hosted)
    custom = draft(provider=None, provider_selection_mode="custom", parameter_values={})
    edited = service.apply_outlet_patch(original, ModelOutletPatchRequest(expected_revision=1,
        profile_selection={**selection(custom), "provider_selection_mode": "custom"},
        connection={"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"}))
    assert edited.identity.provider_id == "custom"
    assert edited.model_profile_key == original.model_profile_key
    assert edited.outlet_id == original.outlet_id
    assert edited.connection.credential_ref == original.connection.credential_ref
    assert "enable_thinking" not in connectivity_request(edited)[3]
    assert "thinking_budget" not in connectivity_request(edited)[3]
    assert connectivity_request(original)[3]["thinking_budget"] == 1024

    switched_back = service.apply_outlet_patch(edited, ModelOutletPatchRequest(expected_revision=1,
        profile_selection=selection(hosted), parameter_values={"enable_thinking": False}))
    assert switched_back.provider_key == "alibaba-cn"
    assert connectivity_request(switched_back)[3]["enable_thinking"] is False
    assert "explicit_custom" not in switched_back.provenance.provider_metadata


def test_explicit_custom_rejects_an_explicit_hosted_provider():
    with pytest.raises(ModelOutletValidationError) as error:
        saved(draft(provider_selection_mode="custom"))
    assert error.value.path == "/provider_profile"
