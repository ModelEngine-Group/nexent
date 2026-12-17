# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Translate an already authorized model record into SDK configuration."""

from datetime import datetime, timezone
from typing import Any

from contracts.constants.environment import MODEL_RESPONSE_DIAGNOSTIC_CHUNKS
from contracts.errors.exceptions import RunModelControlsError
from nexent.core.model_service.compatibility.model_names import add_repo_to_name
from contracts.model_names import get_model_name_from_config
from nexent.core.agents.contracts.config import ModelConfig
from nexent.core.model_service.compatibility.legacy_config import (
    legacy_extra_body,
    legacy_reasoning_budget,
    legacy_reasoning_effort,
    legacy_thinking_enabled,
)
from nexent.core.models.prompt_cache import resolve_prompt_cache_profile

from infrastructure.model_adapter import restore_model_snapshot

COMMON_REASONING_LEVELS = ("low", "medium", "high")

COMMON_REASONING_DEFAULT = "auto"


def create_tenant_default_model_config(record: dict, alias: str, *, include_logprobs: bool) -> ModelConfig:
    """Build the SDK profile used by legacy main_model and sub_model aliases."""
    snapshot = restore_model_snapshot(record, record.get("tenant_id"))
    if snapshot is not None:
        return _resolved_model_config(
            record, snapshot, cite_name=alias,
            extra_body={"logprobs": True} if include_logprobs else None,
        )
    provider = record.get("model_factory")
    return ModelConfig(
        cite_name=alias,
        api_key=record.get("api_key", ""),
        model_name=get_model_name_from_config(record) if record.get("model_name") else "",
        url=record.get("base_url", ""),
        ssl_verify=record.get("ssl_verify", True),
        model_factory=provider,
        timeout_seconds=record.get("timeout_seconds"),
        concurrency_limit=record.get("concurrency_limit"),
        prompt_cache=resolve_prompt_cache_profile(provider),
        extra_body={"logprobs": True} if include_logprobs else None,
    )


def normalize_model_revision(value: datetime | str | None) -> str:
    """Compare catalog timestamps independent of the query's serialization format."""
    if isinstance(value, str) and ("T" in value or " " in value):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if isinstance(value, datetime):
        timestamp = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
        return timestamp.isoformat().replace("+00:00", "Z")
    return value or "legacy"


def model_record_revision(record: dict) -> str:
    return normalize_model_revision(record.get("update_time") or record.get("create_time"))


def _is_thinking_enabled(extra_params: dict[str, Any] | None) -> bool:
    """Return whether the model explicitly or implicitly enables reasoning."""
    if not isinstance(extra_params, dict):
        return False
    if isinstance(extra_params.get("enable_thinking"), bool):
        return extra_params["enable_thinking"]
    return isinstance(extra_params.get("reasoning_effort"), str) or isinstance(
        extra_params.get("reasoning_budget_tokens"), int
    )


def _build_extra_body(
    extra_params: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Build extra_body for ModelConfig from model_record_t.extra_params.

    Merges __custom__ user-defined params into the top level so they flow
    into OpenAI chat.completions.create request body. Returns None when
    there is nothing to pass through so production behaviour is unchanged.
    """
    if not extra_params or not isinstance(extra_params, dict):
        return None
    extra_body = dict(extra_params)
    # These are dedicated ModelConfig fields, not provider request-body keys.
    extra_body.pop("reasoning_effort", None)
    extra_body.pop("reasoning_budget_tokens", None)
    custom = extra_body.pop("__custom__", None)
    if custom and isinstance(custom, dict):
        extra_body.update(custom)
    return extra_body if extra_body else None


def _resolve_reasoning_capability(
    model_name: str,
    base_url: str | None,
    provider_hint: str | None,
) -> dict[str, Any] | None:
    """Resolve catalog reasoning metadata without coupling import-time setup."""
    try:
        from infrastructure.model_catalog_loader import resolve_reasoning_capability
    except ImportError:
        return None
    return resolve_reasoning_capability(
        model_name=model_name,
        base_url=base_url,
        provider_hint=provider_hint,
    )


def _resolve_model_reasoning_effort(
    extra_params: dict[str, Any] | None,
    capability: dict[str, Any] | None,
) -> str | None:
    """Resolve the enabled model's effort from its supported profile."""
    if not isinstance(extra_params, dict) or not _is_thinking_enabled(extra_params):
        return None
    if extra_params.get("reasoning_effort") == "auto":
        return None
    if isinstance(capability, dict) and capability.get("status") == "supported":
        levels = capability.get("levels") or list(COMMON_REASONING_LEVELS)
        default = capability.get("default")
        if default not in levels:
            default = COMMON_REASONING_DEFAULT
    else:
        # Unknown/custom model IDs still use the common generic profile. The
        # provider remains the source of truth when a concrete value is sent.
        levels = list(COMMON_REASONING_LEVELS)
        default = COMMON_REASONING_DEFAULT
    saved = extra_params.get("reasoning_effort")
    if saved in levels:
        return saved
    # Auto is the universal fallback: omit the provider-specific effort so the
    # model can choose its own reasoning depth.
    return None if saved is None or default == COMMON_REASONING_DEFAULT else default


def _resolve_model_reasoning_budget(
    extra_params: dict[str, Any] | None,
    capability: dict[str, Any] | None,
) -> int | None:
    """Resolve a persisted numeric reasoning budget within the source range."""
    if not isinstance(extra_params, dict) or not _is_thinking_enabled(extra_params):
        return None
    value = extra_params.get("reasoning_budget_tokens")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    controls = capability.get("controls") if isinstance(capability, dict) else None
    budget_control = next(
        (
            control
            for control in controls or []
            if isinstance(control, dict) and control.get("type") == "budget_tokens"
        ),
        None,
    )
    if isinstance(budget_control, dict):
        minimum = budget_control.get("min")
        maximum = budget_control.get("max")
        if isinstance(minimum, int) and isinstance(maximum, int):
            return min(maximum, max(minimum, value))
    return value


def create_model_config_from_record(record):
    """Build a complete provider binding from one exact tenant model record."""
    snapshot = restore_model_snapshot(record, record.get("tenant_id"))
    if snapshot is not None:
        return _resolved_model_config(record, snapshot)
    model_name = add_repo_to_name(
        model_repo=record["model_repo"],
        model_name=record["model_name"],
    )
    reasoning_capability = _resolve_reasoning_capability(
        model_name=model_name,
        base_url=record.get("base_url"),
        provider_hint=record.get("model_factory"),
    )
    return ModelConfig(cite_name=record["display_name"],
                        diagnostic_chunks_enabled=MODEL_RESPONSE_DIAGNOSTIC_CHUNKS,
                        api_key=record.get("api_key", ""),
                        model_name=model_name,
                        url=record["base_url"],
                        ssl_verify=record.get("ssl_verify", True),
                        model_factory=record.get("model_factory"),
                        timeout_seconds=record.get("timeout_seconds"),
                        concurrency_limit=record.get("concurrency_limit"),
                        prompt_cache=resolve_prompt_cache_profile(
                            record.get("model_factory")),
                        # W1 step 6: pass capacity columns through so SDK can
                        # honor operator-configured values end to end.
                        max_output_tokens=record.get("max_output_tokens"),
                        max_tokens=record.get("max_tokens"),
                        context_window_tokens=record.get("context_window_tokens"),
                        tokenizer_family=record.get("tokenizer_family"),
                        capacity_source=record.get("capacity_source"),
                        capability_profile_version=record.get("capability_profile_version"),
                        # v2.6.0: pass inference params so model-level
                        # temperature/top_p/extra_params flow into SDK.
                        temperature=record.get("temperature"),
                        top_p=record.get("top_p"),
                        enable_thinking=legacy_thinking_enabled(record.get("extra_params")),
                        reasoning_capability=reasoning_capability,
                        reasoning_effort=legacy_reasoning_effort(
                            record.get("extra_params"), reasoning_capability
                        ),
                        reasoning_budget_tokens=legacy_reasoning_budget(
                            record.get("extra_params"), reasoning_capability
                        ),
                        extra_body=legacy_extra_body(record.get("extra_params")))


def _resolved_model_config(record, snapshot, cite_name=None, *, extra_body=None):
    """Map one frozen outlet into the existing Agent configuration contract."""
    from infrastructure.model_adapter import project_saved_outlet

    return ModelConfig(
        cite_name=cite_name if cite_name is not None else record["display_name"], api_key=record.get("api_key") or "",
        model_name=snapshot.identity.request_model_id, url=snapshot.connection.base_url,
        http_headers=record.get("http_headers") or {},
        resolved_profile=snapshot, model_factory=snapshot.identity.provider_id,
        reasoning_capability=project_saved_outlet(record)["reasoning_capability"],
        temperature=snapshot.parameter_values.get("temperature"), top_p=snapshot.parameter_values.get("top_p"),
        enable_thinking=snapshot.parameter_values.get("enable_thinking") is True,
        reasoning_effort=(snapshot.parameter_values.get("reasoning_effort")
                          if snapshot.parameter_values.get("reasoning_effort") in
                          {"auto", "none", "minimal", "low", "medium", "high", "xhigh", "max"} else None),
        reasoning_budget_tokens=snapshot.parameter_values.get("reasoning_budget_tokens"),
        context_window_tokens=snapshot.capabilities.context.combined_window,
        max_output_tokens=snapshot.capabilities.context.output_limit,
        tokenizer_family=snapshot.context_configuration.tokenizer_family,
        capacity_source=snapshot.context_configuration.capacity_source,
        capability_profile_version=snapshot.context_configuration.capability_profile_version,
        extra_body=extra_body,
    )


def validate_selected_record(record: dict | None) -> dict[str, Any]:
    """Apply identical preflight policy to records resolved by existing callers."""
    if not record or record.get("delete_flag") == "Y":
        raise RunModelControlsError("model_not_available")
    if record.get("model_type", "llm") not in {"llm", "chat"}:
        raise RunModelControlsError("model_type_invalid")
    return record
