# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Long-text preparation and saved-outlet HTTP behavior."""

import pytest
from nexent.core.model_service.profiles.outlet_storage import (
    encode_resolved_model_profile,
)
from nexent.core.model_service.registry import model_service_references


def test_long_text_preparation_uses_saved_outlet_real_http(peer, request, monkeypatch):
    from nexent.core.gateway.model_context import LongContextLLMContext
    from nexent.core.gateway.modality.llm.openai import OpenAILongContextLLMAdapter

    main = request.module
    scenario = "long_text"
    _, _, profile, _, journal, _ = main.setup(peer, scenario)
    adapter = OpenAILongContextLLMAdapter(LongContextLLMContext(
        model_name=profile.identity.request_model_id, base_url=profile.connection.base_url,
        api_key="dummy-loopback", modality="llm_long_context", factory="openai",
        tenant_id=profile.identity.tenant_id, resolved_profile=profile,
    ))
    monkeypatch.setattr(adapter, "_get_tokenizer", lambda: None)
    response, percentage = adapter.analyze_long_text("selected text", "instructions", "analyze")
    assert response.content == "中间正文" and percentage == "100"
    actual = main.records(journal, scenario=scenario)
    assert len(actual) == 1
    assert actual[0]["body"]["messages"] == [
        {"role": "system", "content": "instructions"},
        {"role": "user", "content": "analyze\n\nselected text"},
    ]
    assert actual[0]["body"]["enable_thinking"] is False
    assert "max_tokens" not in actual[0]["body"]
    assert adapter._model.profile == profile


@pytest.mark.parametrize("enabled,expected", [(True, "enabled"), (False, "disabled")])
def test_saved_parameter_transform_reaches_actual_http_body(peer, request, enabled, expected):
    from nexent.core.model_service.profiles.outlet_storage import decode_resolved_model_profile

    main = request.module
    scenario = "parameter-transform"
    service, call, profile, limiter, journal, _ = main.setup(peer, scenario)
    data = profile.model_dump()
    data["outlet_id"] = data["connection"]["credential_ref"]["model_id"] = 42
    data["parameter_values"]["enable_thinking"] = enabled
    rule = next(item for item in data["parameter_rules"] if item["key"] == "enable_thinking")
    rule["api_binding"] = {"path": "/thinking/type", "transform_ref": "thinking_toggle_v1", "transform_version": 1}
    profile = profile.__class__.model_validate(data)
    refs = model_service_references()
    row = encode_resolved_model_profile(profile, registered_references=refs)
    restored = decode_resolved_model_profile(row, registered_references=refs)
    service.invoke(call.model_copy(update={"outlet_id": 42}), restored)
    actual = main.records(journal, scenario=scenario)
    assert len(actual) == 1
    assert actual[0]["body"]["thinking"] == {"type": expected}
    assert "enable_thinking" not in actual[0]["body"]
    assert restored.parameter_values["enable_thinking"] is enabled
    assert not limiter._entries


@pytest.mark.parametrize("enabled", [True, False])
def test_migrated_legacy_configuration_reaches_shared_http_without_extra_defaults(peer, request, enabled):
    from management.services.model.outlet.migration import build_legacy_outlet_snapshot

    main = request.module
    scenario = "legacy-migration"
    service, call, _, limiter, journal, _ = main.setup(peer, scenario)
    root, _ = peer
    record = {"model_id": 42, "tenant_id": "loopback-tenant", "model_type": "llm",
        "model_name": "unlisted-legacy-model", "model_factory": "custom", "api_key": "dummy-loopback",
        "base_url": f"{root}/v1?scenario={scenario}", "temperature": 0, "top_p": None,
        "extra_params": {"enable_thinking": enabled, "__custom__": {"custom_options": {"flag": False, "count": 0}}}}
    profile = build_legacy_outlet_snapshot(record, legacy_capability=None, migrated_at="2026-10-14T12:00:00Z")
    service.invoke(call.model_copy(update={"outlet_id": 42}), profile)
    actual = main.records(journal, scenario=scenario)
    assert len(actual) == 1
    body = actual[0]["body"]
    assert body["model"] == "unlisted-legacy-model" and body["temperature"] == 0 and "top_p" not in body
    assert body["enable_thinking"] is enabled
    assert body["custom_options"] == {"flag": False, "count": 0}
    assert "thinking_budget" not in body and "max_tokens" not in body
    assert profile.capabilities.context.combined_window == 200000
    assert profile.provenance.provider_metadata["migration"]["reviewed_revision"] is None
    assert not limiter._entries
