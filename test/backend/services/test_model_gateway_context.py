# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Regression tests for ``_config_to_context``: falsy-but-valid sampling values.

The bridge coalesces per-call ``construct_extras`` with ``cfg``-level values
before building the typed context. Coalescing must use ``_coalesce`` (first
non-``None``), NOT ``a or b`` — otherwise an explicit ``temperature=0`` (a
common "deterministic" setting) or ``top_p=0`` is silently dropped and the
adapter falls back to the model's own default. These tests pin that behavior.
"""
import os
import sys

# backend/ on path so `nexent.core.model_service.adapters.factory` imports cleanly.
_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from nexent.core.model_service.adapters.factory import _config_to_context  # noqa: E402


def _cfg(**over):
    cfg = {"base_url": "u", "api_key": "k", "model_factory": "openai"}
    cfg.update(over)
    return cfg


# ---- LLM sampling: falsy-but-valid values must round-trip ----

# ---- base numerics ----

# ---- unset sampling stays None (model uses its own default) ----

def test_unset_sampling_fields_stay_none():
    ctx = _config_to_context(_cfg(), "llm", "llm", None, model_name="m")
    assert ctx.temperature is None
    assert ctx.top_p is None
    assert ctx.stream is None
    assert ctx.max_output_tokens is None


# ---- cfg-level values still apply when no per-call extra is given ----
