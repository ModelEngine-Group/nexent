# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for ModelCapacityResolver (W1)."""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

# Build a minimal `nexent.core.models` package skeleton in sys.modules so we can
# import the capacity_resolver and tokenizer_registry modules without triggering
# the SDK's full __init__ chain (which pulls smolagents, mem0, etc.).
_SDK_ROOT = Path(__file__).resolve().parents[4] / "sdk" / "nexent"

for pkg_name, pkg_path in (
    ("nexent", _SDK_ROOT),
    ("nexent.core", _SDK_ROOT / "core"),
    ("nexent.core.models", _SDK_ROOT / "core" / "models"),
):
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(pkg_path)]
        sys.modules[pkg_name] = pkg


def _load(module_name: str, file_path: Path):
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


_capacity_resolver = _load(
    "nexent.core.models.capacity_resolver",
    _SDK_ROOT / "core" / "models" / "capacity_resolver.py",
)
_load(
    "nexent.core.models.tokenizer_registry",
    _SDK_ROOT / "core" / "models" / "tokenizer_registry.py",
)

CapabilityProfile = _capacity_resolver.CapabilityProfile
InvalidCapacityConfiguration = _capacity_resolver.InvalidCapacityConfiguration
ModelCapacitySnapshot = _capacity_resolver.ModelCapacitySnapshot
ProviderCapabilityUnknown = _capacity_resolver.ProviderCapabilityUnknown
RESOLVER_VERSION = _capacity_resolver.RESOLVER_VERSION
RequestedOutputExceedsCap = _capacity_resolver.RequestedOutputExceedsCap
compute_fingerprint = _capacity_resolver.compute_fingerprint
resolve_capacity = _capacity_resolver.resolve_capacity

import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402


def _gpt4o_profile() -> CapabilityProfile:
    return CapabilityProfile(
        provider="openai",
        model_name="gpt-4o",
        capability_profile_version="openai/gpt-4o@1",
        window_shape="combined",
        context_window_tokens=128_000,
        max_output_tokens=16_384,
        default_output_reserve_tokens=4_096,
        tokenizer_family="o200k_base",
    )


def _separate_limit_profile() -> CapabilityProfile:
    """A synthetic profile exercising the separate-input-limit path.

    No real day-one model uses this shape, but the budget code must support it.
    """
    return CapabilityProfile(
        provider="testprovider",
        model_name="separate-limit-model",
        capability_profile_version="testprovider/separate@1",
        window_shape="separate",
        context_window_tokens=None,
        max_input_tokens=32_768,
        max_output_tokens=4_096,
        default_output_reserve_tokens=1_024,
        tokenizer_family=None,
    )


def _catalog(*profiles: CapabilityProfile) -> dict:
    return {(p.provider, p.model_name): p for p in profiles}


def test_max_output_exceeding_context_window_is_rejected():
    bad_profile = CapabilityProfile(
        provider="x", model_name="y", capability_profile_version="x/y@1",
        window_shape="combined", context_window_tokens=4_096,
        max_output_tokens=8_192, default_output_reserve_tokens=1_024,
    )
    with pytest.raises(InvalidCapacityConfiguration):
        resolve_capacity(
            model_id="y",
            provider="x",
            capability_profiles=_catalog(bad_profile),
        )


def test_separate_input_limit_cannot_replace_a_missing_combined_window():
    with pytest.raises(ProviderCapabilityUnknown):
        resolve_capacity(model_id="separate-limit-model", provider="testprovider",
                         capability_profiles=_catalog(_separate_limit_profile()))


def test_separate_input_limit_with_combined_takes_minimum():
    profile = CapabilityProfile(
        provider="x", model_name="y", capability_profile_version="x/y@1",
        window_shape="combined", context_window_tokens=128_000,
        max_input_tokens=16_000, max_output_tokens=4_096,
        default_output_reserve_tokens=512,
    )
    snap = resolve_capacity(
        model_id="y", provider="x",
        capability_profiles=_catalog(profile),
    )
    assert snap.provider_input_limit_tokens == 128_000


def test_negative_or_zero_capacity_is_rejected():
    with pytest.raises(InvalidCapacityConfiguration):
        resolve_capacity(
            model_id="bad", provider="x",
            operator_overrides={"context_window_tokens": 0},
            capability_profiles={},
        )
    with pytest.raises(InvalidCapacityConfiguration):
        resolve_capacity(
            model_id="bad", provider="x",
            operator_overrides={"context_window_tokens": -100},
            capability_profiles={},
        )


def test_retired_input_limit_is_ignored_even_above_combined_window():
    snap = resolve_capacity(model_id="controlled", provider="x",
        operator_overrides={"context_window_tokens": 128000, "max_input_tokens": 200000}, capability_profiles={})
    assert snap.max_input_tokens is None
    assert snap.provider_input_limit_tokens == 128000
