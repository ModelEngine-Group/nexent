# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""List available models and apply preset defaults to managed records."""

from typing import Any, Dict, List, Optional

from contracts.model.catalog import (
    _enrich_catalog_profile_reasoning,
    get_model_profile,
    get_provider_info,
    infer_provider_from_base_url,
    load_model_catalog,
)
from contracts.model.requests import ModelCatalogProfile, ModelCatalogProviderInfo


def _is_empty_value(value: Any) -> bool:
    """0 / False are allowed for int/bool flags; treat None / "" as empty."""
    if value is None:
        return True
    return isinstance(value, str) and value.strip() == ""


# Mapping: target field on model_data -> source field on profile.
# Rationale: keep ModelCatalogProfile focused; map legacy aliases here so
# the catalog schema stays stable.
_CATALOG_DEFAULT_FIELD_MAP: Dict[str, str] = {
    "model_type": "model_type",
    "display_name": "display_name",
    "base_url": "base_url",
    "model_factory": "model_factory",
    "context_window_tokens": "context_window_tokens",
    "max_input_tokens": "max_input_tokens",
    "max_output_tokens": "max_output_tokens",
    "default_output_reserve_tokens": "default_output_reserve_tokens",
    "tokenizer_family": "tokenizer_family",
    "expected_chunk_size": "expected_chunk_size",
    "maximum_chunk_size": "maximum_chunk_size",
    "chunk_batch": "chunk_batch",
    "timeout_seconds": "timeout_seconds",
    "concurrency_limit": "concurrency_limit",
    "capability_profile_version": "capability_profile_version",
    # Provider-enforced sampling temperature (reasoning-only models). Only
    # fills when the user has not set a temperature themselves.
    "temperature": "forced_temperature",
}


def _apply_field_defaults(model_data: Dict[str, Any], profile_dict: Dict[str, Any]) -> bool:
    """Fill every empty target field from the profile; True when any value applied."""
    applied = False
    for target, source in _CATALOG_DEFAULT_FIELD_MAP.items():
        if _is_empty_value(model_data.get(target)):
            catalog_value = profile_dict.get(source)
            if catalog_value is not None and catalog_value != "":
                model_data[target] = catalog_value
                applied = True
    return applied


def _apply_special_defaults(model_data: Dict[str, Any], profile: ModelCatalogProfile) -> bool:
    """Apply the non-field-map defaults: embedding dimension and STT/TTS hints."""
    applied = False
    # Special: embedding vector dimension -> legacy max_tokens column.
    # The existing service layer already sets max_tokens from dimension for
    # embedding records; duplicating here is safe because we only fill when
    # the target is empty.
    if profile.dimension and _is_empty_value(model_data.get("max_tokens")):
        current_type = model_data.get("model_type") or profile.model_type
        if current_type in ("embedding", "multi_embedding"):
            model_data["max_tokens"] = profile.dimension
            applied = True

    # STT/TTS auth-hint fields: when the profile marks them as required,
    # make sure the form fields exist so the UI can prompt the user.
    if profile.requires_appid and model_data.get("model_appid") is None:
        model_data["model_appid"] = ""
        applied = True
    if profile.requires_access_token and model_data.get("access_token") is None:
        model_data["access_token"] = ""
        applied = True
    return applied


def _resolve_catalog_profile(
    model_data: Dict[str, Any],
    provider_hint: Optional[str],
) -> Optional[ModelCatalogProfile]:
    """Locate the catalog profile for a model_data row; None when unresolvable."""
    if not provider_hint:
        provider_hint = infer_provider_from_base_url(
            str(model_data.get("base_url") or "")
        )
    if not provider_hint:
        return None

    model_name = str(model_data.get("model_name") or "").strip()
    if not model_name:
        return None

    return get_model_profile(provider_hint, model_name)


def apply_catalog_defaults(
    model_data: Dict[str, Any],
    provider_hint: Optional[str],
) -> bool:
    """Fill empty/absent fields in ``model_data`` from the catalog.

    Rules (priority, highest first):
      1. Any truthy user-provided value on ``model_data`` is kept untouched.
      2. A value from the matching catalog profile is used as the default.
      3. If ``provider_hint`` is empty, try to infer it from ``base_url``.

    Args:
        model_data: The mutable dict about to be persisted.  This call mutates
            it in place.
        provider_hint: Explicit provider id (silicon/dashscope/...).  Pass
            ``None`` / ``""`` to let the loader infer from URL.

    Returns:
        ``True`` when any catalog default was actually applied (useful for
        logging/metrics).  ``False`` when the profile was not found or no
        fields needed filling.
    """
    if not isinstance(model_data, dict):
        return False

    profile = _resolve_catalog_profile(model_data, provider_hint)
    if profile is None:
        return False

    applied = _apply_field_defaults(model_data, profile.model_dump())
    applied = _apply_special_defaults(model_data, profile) or applied

    if applied and not model_data.get("capacity_source"):
        # Tag capacity_source = "profile" only if the caller didn't already set one.
        model_data["capacity_source"] = "profile"
    return applied


def list_catalog_providers() -> List[ModelCatalogProviderInfo]:
    """List all providers that have at least metadata declared in the catalog."""
    catalog = load_model_catalog()
    result: List[ModelCatalogProviderInfo] = []
    for provider_id in (catalog.get("providers", {}) or {}).keys():
        info = get_provider_info(provider_id)
        if info is not None:
            result.append(info)
    return result


def list_models_by_provider(
    provider_id: str,
    model_type: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """List catalog models for a provider, optionally filtered by model_type.

    Each returned entry is a plain dict with::

        {"model_name": str, "profile": ModelCatalogProfile.dict()}

    This format is intentionally JSON-serializable so it can be sent directly
    to the HTTP API layer.
    """
    if not provider_id:
        return []
    catalog = load_model_catalog()
    provider = (catalog.get("providers", {}) or {}).get(
        str(provider_id).strip()
    )
    if not provider:
        return []

    models = provider.get("models") or {}
    results: List[Dict[str, Any]] = []
    for model_name, profile in models.items():
        if model_type and profile.model_type != str(model_type).strip():
            continue
        profile = _enrich_catalog_profile_reasoning(provider_id, model_name, profile)
        results.append(
            {
                "provider_key": provider_id,
                "model_name": model_name,
                "profile": profile.model_dump(mode="json"),
            }
        )
    return results


def dump_full_catalog() -> Dict[str, Any]:
    """Return the fully-normalized catalog in one serializable payload.

    The frontend only needs a single HTTP call to fetch this payload; all
    filtering (provider, model_type) and lookups are then performed locally.

    Returned structure::

        {
          "version": "1.0.0",
          "metadata": { ... },
          "providers": [
            {
              "provider_info": ModelCatalogProviderInfo(...),
              "models": [ ModelCatalogModelEntry, ... ]
            },
            ...
          ]
        }

    Both ``provider_info`` and each entry of ``models`` use the same snake_case
    shape the existing endpoints return -- no frontend mapping is required.
    """
    catalog = load_model_catalog()
    providers_raw = catalog.get("providers", {}) or {}

    providers: List[Dict[str, Any]] = []
    for provider_id in providers_raw.keys():
        info = get_provider_info(provider_id)
        if info is None:
            continue
        models = list_models_by_provider(provider_id)
        providers.append(
            {
                "provider_info": info.model_dump(mode="json"),
                "models": models,
            }
        )

    return {
        "version": str(catalog.get("version") or "0.0.0"),
        "metadata": catalog.get("metadata") or {},
        "providers": providers,
    }
