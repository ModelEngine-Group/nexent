# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve and pin the provider body stored on an Agent version."""

import hmac
import json
import math
from typing import Any

from nexent.core.agents.contracts.config import ModelConfig

from agentos.protocol import TurnModelGeneration
from contracts.constants import environment
from contracts.errors.exceptions import RunModelControlsError
from agentos.settings import WorkbenchGenerationConfig
from nexent.core.model_service.compatibility.reasoning import reasoning_controls


def merge_provider_body(default: dict | None, extra_params: dict) -> dict | None:
    merged = dict(default or {})
    for key, value in extra_params.items():
        if key in {"enable_thinking", "reasoning_effort", "reasoning_budget_tokens"}:
            continue
        if key == "__custom__" and isinstance(value, dict):
            for name, custom in value.items():
                if custom is None:
                    merged.pop(name, None)
                else:
                    merged[name] = custom
        else:
            merged[key] = value
    return merged or None


def get_provider_body_patch(overrides: dict | None, model_id: int) -> dict | None:
    entry = (overrides or {}).get(str(model_id))
    patch = entry.get("extra_params") if isinstance(entry, dict) else None
    return patch if isinstance(patch, dict) and patch else None


def provider_body_revision(scope: tuple[str, int, int, int], body: dict | None) -> str:
    if not environment.JWT_SECRET:
        raise ValueError("AgentOS signing is not configured")
    key = hmac.digest(environment.JWT_SECRET.encode(), b"nexent/agentos/provider-body/v1", "sha256")
    payload = json.dumps([scope, body], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.digest(key, payload, "sha256").hex()


def overlay_root_model(base: ModelConfig, values: dict[str, Any], alias: str) -> ModelConfig:
    """Apply only present fields and validate active effort/budget intent."""
    root = base.model_copy(deep=True)
    root.cite_name = alias
    explicit_sampling = []
    for key, maximum in (("temperature", 2), ("top_p", 1)):
        value = values.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= maximum:
            raise RunModelControlsError("model_controls_invalid")
        explicit_sampling.append(key)
        setattr(root, key, value)
    if explicit_sampling:
        root.explicit_sampling = explicit_sampling
        # OpenAI's extra_body can otherwise shadow the canonical keyword values.
        root.extra_body = {k: v for k, v in (root.extra_body or {}).items() if k not in explicit_sampling} or None
    if not any(k in values for k in ("deep_thinking", "thinking_effort", "reasoning_budget_tokens")):
        return root
    enabled = values.get("deep_thinking", base.enable_thinking)
    effort = values.get("thinking_effort")
    budget = values.get("reasoning_budget_tokens")
    controls = reasoning_controls(base.reasoning_capability)
    effort_control = next((c for c in controls if c.get("type") == "effort"), None)
    budget_control = next((c for c in controls if c.get("type") == "budget_tokens"), None)
    if enabled:
        if not controls:
            raise RunModelControlsError("model_controls_invalid")
        if effort not in (None, "auto") and budget not in (None, 0):
            raise RunModelControlsError("model_controls_invalid")
        if effort not in (None, "auto"):
            if not effort_control or effort not in effort_control.get("values", []):
                raise RunModelControlsError("model_controls_invalid")
            root.reasoning_effort = effort
            root.reasoning_budget_tokens = None
        elif effort == "auto":
            # Resolve against the immutable model/Agent defaults, never last turn.
            root.reasoning_effort = base.reasoning_effort
        if budget is not None:
            if not budget_control or (budget > 0 and not budget_control["min"] <= budget <= budget_control["max"]):
                raise RunModelControlsError("model_controls_invalid")
            root.reasoning_budget_tokens = budget or base.reasoning_budget_tokens
            root.reasoning_effort = None
        elif budget_control and effort == "auto":
            root.reasoning_effort = None
    else:
        root.reasoning_effort = None
        root.reasoning_budget_tokens = None
    if "deep_thinking" in values:
        root.enable_thinking = enabled
    extra = dict(root.extra_body or {})
    if "deep_thinking" in values:
        extra["enable_thinking"] = enabled
    if any(k in values for k in ("deep_thinking", "thinking_effort", "reasoning_budget_tokens")):
        extra.pop("reasoning_effort", None)
        extra.pop("reasoning_budget_tokens", None)
    root.extra_body = extra or None
    return root


def apply_turn_model_generation(base: ModelConfig, generation: TurnModelGeneration, alias: str) -> ModelConfig:
    """Replay request settings followed by legacy controls, preserving the base model."""
    settings = generation.settings.model_dump(exclude_unset=True) if generation.settings is not None else {}
    root = overlay_root_model(base, settings, alias)
    legacy = {}
    if generation.reasoning_effort is not None:
        legacy["thinking_effort"] = generation.reasoning_effort
    if generation.reasoning_budget_tokens is not None:
        legacy["reasoning_budget_tokens"] = generation.reasoning_budget_tokens
    return overlay_root_model(root, legacy, alias) if legacy else root


def apply_run_model_generation(
    base: ModelConfig, alias: str, root_generation: WorkbenchGenerationConfig | None,
    turn_generation: TurnModelGeneration | None,
) -> ModelConfig:
    if root_generation is not None:
        base = overlay_root_model(base, root_generation.model_dump(), alias)
    if turn_generation is not None:
        base = apply_turn_model_generation(base, turn_generation, alias)
    return base


def bind_agent_model_profiles(model_list, root_config, root_info, load_agent_info):
    """Give each Agent's selected outlet an independent parameter view."""
    from copy import deepcopy
    from uuid import uuid4

    from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile
    from nexent.core.model_service.profiles.runtime_parameters import merge_agent_parameters

    originals = {model.cite_name: model for model in model_list}

    def bind(config, info=None):
        model = originals.get(config.model_name)
        profile = getattr(model, "resolved_profile", None)
        if isinstance(profile, ResolvedModelProfile):
            if info is None:
                info = load_agent_info(config.agent_id, config.version_no)
            entry = ((info or {}).get("model_params_override") or {}).get(str(profile.outlet_id))
            if entry:
                resolved = merge_agent_parameters(profile, entry)
                private = deepcopy(model)
                private.cite_name = "agent_model_" + uuid4().hex
                private.resolved_profile = resolved
                for key in ("temperature", "top_p", "enable_thinking", "reasoning_effort", "reasoning_budget_tokens"):
                    value = resolved.parameter_values.get(key)
                    setattr(private, key, value is True if key == "enable_thinking" else value)
                model_list.append(private)
                config.model_name = private.cite_name
        for child in getattr(config, "worker_agents", []):
            bind(child)

    bind(root_config, root_info)


def apply_legacy_root_model_overrides(models, overrides, load_model):
    """Apply old per-Agent sampling controls to the matching non-profile model."""
    from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile

    for model_id_str, override_entry in overrides.items():
        if not isinstance(override_entry, dict):
            continue
        try:
            override_model_id = int(model_id_str)
        except (ValueError, TypeError):
            continue
        override_model_info = load_model(override_model_id)
        if not override_model_info:
            continue
        display_name = override_model_info.get("display_name")
        if not display_name:
            continue
        for mc in models:
            if isinstance(getattr(mc, "resolved_profile", None), ResolvedModelProfile):
                continue  # Saved outlets were bound independently for each Agent above.
            if mc.cite_name == display_name:
                if override_entry.get("temperature") is not None:
                    mc.temperature = override_entry["temperature"]
                if override_entry.get("top_p") is not None:
                    mc.top_p = override_entry["top_p"]
                override_extra = override_entry.get("extra_params")
                if override_extra and isinstance(override_extra, dict):
                    for k, v in override_extra.items():
                        if k == "enable_thinking":
                            if isinstance(v, bool):
                                mc.enable_thinking = v
                                if not v:
                                    mc.reasoning_effort = None
                                    mc.reasoning_budget_tokens = None
                            continue
                        if k == "reasoning_effort":
                            if isinstance(v, str):
                                mc.reasoning_effort = v
                            continue
                        if k == "reasoning_budget_tokens":
                            if (
                                isinstance(v, int)
                                and not isinstance(v, bool)
                                and v > 0
                            ):
                                mc.reasoning_budget_tokens = v
                            continue
                    mc.extra_body = merge_provider_body(mc.extra_body, override_extra)
                if override_entry.get("reasoning_effort") is not None:
                    mc.reasoning_effort = override_entry["reasoning_effort"]
                if override_entry.get("reasoning_budget_tokens") is not None:
                    budget = override_entry["reasoning_budget_tokens"]
                    if (
                        isinstance(budget, int)
                        and not isinstance(budget, bool)
                        and budget > 0
                    ):
                        mc.reasoning_budget_tokens = budget
                break
