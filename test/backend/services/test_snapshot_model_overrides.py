# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify ownership and precedence of per-turn generation controls."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tools.snapshot import generation as gen


def test_provider_body_patch_removes_custom_fields_without_mutating_defaults():
    defaults = {"keep": 1, "remove": 2}
    patch = {"enable_thinking": True, "other": 4, "__custom__": {"remove": None, "added": 3}}
    assert gen.merge_provider_body(defaults, patch) == {"keep": 1, "added": 3, "other": 4}
    assert defaults == {"keep": 1, "remove": 2}
    assert gen.get_provider_body_patch({"3": {"extra_params": patch}}, 3) == patch
    assert gen.get_provider_body_patch({"4": {}}, 3) is None


def test_provider_revision_is_bound_to_scope(mocker):
    mocker.patch.object(gen.environment, "JWT_SECRET", "")
    with pytest.raises(ValueError, match="signing"):
        gen.provider_body_revision(("tenant", 1, 0, 2), {})
    gen.environment.JWT_SECRET = "test-only"
    assert gen.provider_body_revision(("tenant", 1, 0, 2), {}) != gen.provider_body_revision(("other", 1, 0, 2), {})


def test_legacy_override_is_limited_to_selected_model():
    model = SimpleNamespace(cite_name="selected", extra_body={"remove": 1})
    other = SimpleNamespace(cite_name="other")
    load = Mock(side_effect=[None, {}, {"display_name": "selected"}])
    overrides = {"bad": {}, "1": None, "2": {}, "3": {}, "4": {
        "temperature": 0, "top_p": 0.7, "reasoning_effort": "high", "reasoning_budget_tokens": 128,
        "extra_params": {"enable_thinking": True, "reasoning_effort": "low", "reasoning_budget_tokens": 64,
                         "__custom__": {"remove": None}},
    }}
    gen.apply_legacy_root_model_overrides([other, model], overrides, load)
    assert model.temperature == 0 and model.top_p == 0.7 and model.extra_body is None
    assert model.enable_thinking and model.reasoning_effort == "high" and model.reasoning_budget_tokens == 128
    assert vars(other) == {"cite_name": "other"}
    gen.apply_legacy_root_model_overrides([model], {"4": {"extra_params": {"enable_thinking": False}}},
                                          lambda _: {"display_name": "selected"})
    assert not model.enable_thinking and model.reasoning_effort is None and model.reasoning_budget_tokens is None


@pytest.fixture
def base(mocker):
    mocker.patch.object(gen, "reasoning_controls", return_value=[
        {"type": "effort", "values": ["low", "high"]}, {"type": "budget_tokens", "min": 10, "max": 100},
    ])
    model = SimpleNamespace(extra_body={"temperature": 1, "reasoning_effort": "low"}, enable_thinking=True,
                            reasoning_effort="low", reasoning_budget_tokens=10, reasoning_capability={})
    model.model_copy = lambda **kwargs: SimpleNamespace(**vars(model))
    return model


@pytest.mark.parametrize("controls", [{"temperature": True}, {"top_p": 1.1}, {"thinking_effort": "invalid"},
                                      {"reasoning_budget_tokens": 101}, {"thinking_effort": "low", "reasoning_budget_tokens": 50}])
def test_invalid_controls(base, controls):
    with pytest.raises(gen.RunModelControlsError):
        gen.overlay_root_model(base, controls, "turn")


def test_canonical_sampling_and_thinking_replace_extra_body(base):
    root = gen.overlay_root_model(base, {"temperature": 0, "deep_thinking": False}, "turn")
    assert root.extra_body == {"enable_thinking": False}
    assert root.explicit_sampling == ["temperature"] and base.extra_body["temperature"] == 1
    assert gen.overlay_root_model(base, {"thinking_effort": "high"}, "turn").reasoning_effort == "high"
    assert gen.overlay_root_model(base, {"thinking_effort": "auto"}, "turn").reasoning_effort is None
    assert gen.overlay_root_model(base, {"reasoning_budget_tokens": 60}, "turn").reasoning_budget_tokens == 60
