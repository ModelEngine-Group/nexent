# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
from typing import List

from contracts.constants.constants import DEFAULT_EXPECTED_CHUNK_SIZE, DEFAULT_MAXIMUM_CHUNK_SIZE
from contracts.model.requests import ModelConnectStatusEnum
from contracts.model.requests import ModelRequest
from contracts.constants.constants import DASHSCOPE_REALTIME_BASE_URL
from contracts.model.requests import ProviderEnum
from infrastructure.rdb.model_records import get_models_by_tenant_factory_type
from nexent.core.model_service.compatibility.model_names import add_repo_to_name
from contracts.model.names import split_repo_name
from management.services.model.probe import (
    _infer_model_factory,
    embedding_dimension_check,
)
from management.services.model.providers.base import AbstractModelProvider
from management.services.model.providers.modelengine_provider import (
    MODEL_ENGINE_NORTH_PREFIX,
    ModelEngineProvider,
    get_model_engine_raw_url,
)
from management.services.model.providers.openai_provider import OpenAICompatibleProvider
from management.services.model.providers.silicon_provider import SiliconModelProvider

logger = logging.getLogger("model_provider")


# =============================================================================
# Provider Factory and Public API
# =============================================================================


async def get_provider_models(model_data: dict) -> List[dict]:
    """
    Get model list based on provider.

    ModelEngine is dispatched to its dedicated provider class: its models
    endpoint lives at {host}/open/router/v1/models (not the OpenAI
    /models path), the response uses ModelEngine's own type taxonomy
    ("chat"/"embed"/"multimodal"/...) that must be mapped to internal
    types, each model must carry its host so prepare_model_dict can build
    the full base_url later, and its endpoints serve self-signed
    certificates (ssl=False). All other providers are queried via the
    standard OpenAI-compatible GET {base_url}/models endpoint.

    Args:
        model_data: Model data containing provider information

    Returns:
        List of models from the specified provider
    """
    provider_key = (model_data.get("provider") or "").lower()
    if provider_key == ProviderEnum.MODELENGINE.value:
        client: AbstractModelProvider = ModelEngineProvider()
    else:
        client = OpenAICompatibleProvider()
    return await client.get_models(model_data)


# =============================================================================
# Model Dictionary Preparation
# =============================================================================


async def prepare_model_dict(
    provider: str, model: dict, model_url: str, model_api_key: str, *, user_id, tenant_id
) -> dict:
    """
    Construct a model configuration dictionary that is ready to be stored in the
    database. This utility centralises the logic that was previously embedded in
    the *batch_create_models* route so that it can be reused elsewhere and keep
    the router implementation concise.

    Args:
        provider: Name of the model provider (e.g. "silicon", "openai", "modelengine").
        model:      A single model item coming from the provider list.
        model_url:  Base URL for the provider API.
        model_api_key: API key that should be saved together with the model.

    Returns:
        A dictionary ready to be passed to *create_model_record*.
    """
    # Split repo/name once so it can be reused multiple times.
    if not model.get("id"):
        raise ValueError("batch model entry is missing required field 'id'")
    model_repo, model_name = split_repo_name(model["id"])
    model_display_name = add_repo_to_name(model_repo, model_name)

    # Initialize chunk size variables for all model types; only embeddings use them
    expected_chunk_size = None
    maximum_chunk_size = None
    chunk_batch = None

    # For embedding models, apply default values when chunk sizes are null
    if model["model_type"] in ["embedding", "multi_embedding"]:
        expected_chunk_size = model.get(
            "expected_chunk_size", DEFAULT_EXPECTED_CHUNK_SIZE
        )
        maximum_chunk_size = model.get("maximum_chunk_size", DEFAULT_MAXIMUM_CHUNK_SIZE)
        chunk_batch = model.get("chunk_batch", 10)

    # For ModelEngine provider, extract the host from model's base_url
    # We'll append the correct path later
    if provider == ProviderEnum.MODELENGINE.value:
        # Get the raw host URL from model (e.g., "https://120.253.225.102:50001")
        raw_model_url = model.get("base_url", "")
        model_url = get_model_engine_raw_url(raw_model_url)

    # Build the canonical representation using the existing Pydantic schema for
    # consistency of validation and default handling.
    # For embedding/multi_embedding models, max_tokens will be set via connectivity check later,
    # so use 0 as placeholder if not provided.
    # Set default timeout_seconds to 120 for LLM models (embedding models don't need it).
    model_type = model["model_type"]
    is_embedding_type = model_type in ["embedding", "multi_embedding"]
    max_tokens_value = model.get("max_tokens", 0) if not is_embedding_type else 0
    timeout_seconds_value = 120 if not is_embedding_type else None

    # W1/W2 capacity fields. The frontend batch-add resolves these in
    # buildBatchModelData (row override -> top-level batch default) and
    # sends them per row tagged with capacity_source. Two cases:
    #   - capacity_source="operator": the operator explicitly saved these
    #     values (top-level batch default panel or per-row gear modal).
    #     Persist them. Without this branch the ModelRequest defaults kick
    #     in (all None) and every freshly batch-created row lands with
    #     context_window_tokens=NULL, max_output_tokens=NULL even though
    #     the user filled the panel -- the glm-5.1/glm-5.2 incident.
    #   - capacity_source="provider_candidate" (or anything else): per the
    #     W1 design these are advisory UI hints surfaced from the catalog
    #     by _extract_capacity_hints. They are shown to the user as
    #     suggestions but not auto-persisted; only operator acceptance
    #     should write them.
    is_operator_capacity = model.get("capacity_source") == "operator"
    capacity_kwargs = (
        {
            "context_window_tokens": model.get("context_window_tokens"),
            "max_input_tokens": model.get("max_input_tokens"),
            "max_output_tokens": model.get("max_output_tokens"),
            "default_output_reserve_tokens": model.get("default_output_reserve_tokens"),
            "tokenizer_family": model.get("tokenizer_family"),
            "capacity_source": "operator",
            "capability_profile_version": model.get("capability_profile_version"),
        }
        if is_operator_capacity
        else {}
    )

    model_obj = ModelRequest(
        model_factory=provider,
        model_name=model_name,
        model_type=model_type,
        api_key=model_api_key,
        max_tokens=max_tokens_value,
        display_name=model_display_name,
        expected_chunk_size=expected_chunk_size,
        maximum_chunk_size=maximum_chunk_size,
        chunk_batch=chunk_batch,
        timeout_seconds=timeout_seconds_value,
        **capacity_kwargs,
    )

    # W11 accept-signal fields live on ModelRequest for app-layer ingest but
    # are audit-only and have no DB column. model_dump() would otherwise
    # resurrect them as None and SQLAlchemy raises "Unconsumed column names"
    # at insert time. Exclude before the dict reaches create_model_record.
    model_dict = model_obj.model_dump(
        exclude={
            "accepted_suggestion_match_kind",
            "accepted_capability_profile_version",
        }
    )
    model_dict["model_repo"] = model_repo or ""

    # Determine the correct base_url and, for embeddings, update the actual
    # dimension by performing a real connectivity check.
    if model["model_type"] in ["embedding", "multi_embedding"]:
        if (
            provider == ProviderEnum.DASHSCOPE.value
            and model["model_type"] == "embedding"
        ):
            model_dict["base_url"] = f"{model_url.rstrip('/')}/embeddings"
        elif provider == ProviderEnum.MODELENGINE.value:
            model_dict["base_url"] = (
                f"{model_url.rstrip('/')}/{MODEL_ENGINE_NORTH_PREFIX}/embeddings"
            )
        elif "/embeddings" in model_url:
            # URL already contains /embeddings endpoint, use as-is
            model_dict["base_url"] = model_url.rstrip("/")
        else:
            model_dict["base_url"] = f"{model_url.rstrip('/')}/embeddings"
        model_dict["max_tokens"] = await embedding_dimension_check(model_dict, user_id=user_id, tenant_id=tenant_id)
    elif (
        model["model_type"] in ("stt", "tts")
        and provider == ProviderEnum.DASHSCOPE.value
    ):
        model_dict["base_url"] = DASHSCOPE_REALTIME_BASE_URL
    elif model["model_type"] == "rerank":
        if provider == ProviderEnum.DASHSCOPE.value:
            model_dict["base_url"] = (
                f"{model_url.replace('compatible-mode/v1', 'api/v1').rstrip('/')}/services/rerank/text-rerank/text-rerank"
            )
        else:
            model_dict["base_url"] = f"{model_url.rstrip('/')}/rerank"
    else:
        # For non-embedding models
        if provider == ProviderEnum.MODELENGINE.value:
            # Ensure ModelEngine models have the full API path
            model_dict["base_url"] = (
                f"{model_url.rstrip('/')}/{MODEL_ENGINE_NORTH_PREFIX}"
            )
        else:
            model_dict["base_url"] = model_url

    # ModelEngine models don't support SSL verification
    if provider == ProviderEnum.MODELENGINE.value:
        model_dict["ssl_verify"] = False

    # All newly created models start in NOT_DETECTED status.
    model_dict["connect_status"] = ModelConnectStatusEnum.NOT_DETECTED.value

    if model_type in ("vlm", "vlm2", "vlm3", "vlm4"):
        inferred_factory = _infer_model_factory(
            model_type, model_dict.get("base_url", ""), model_dict.get("model_factory")
        )
        if inferred_factory:
            model_dict["model_factory"] = inferred_factory

    return model_dict


def merge_existing_model_attributes(
    model_list: List[dict],
    tenant_id: str,
    provider: str,
    model_type: str,
    fields: List[str] = None,
) -> List[dict]:
    """
    Merge existing model's attributes into the model list.

    Args:
        model_list: List of models
        tenant_id: Tenant ID
        provider: Provider
        model_type: Model type
        fields: List of fields to merge (defaults to max_tokens, api_key, timeout_seconds, concurrency_limit)

    Returns:
        List[dict]: Merged model list
    """
    if fields is None:
        fields = ["max_tokens", "api_key", "timeout_seconds", "concurrency_limit"]

    # v2.6.0: When model_type is None/empty (multi-type discovery), skip merge
    # because get_models_by_tenant_factory_type filters by a single model_type.
    if not model_type:
        return model_list

    if model_type == "embedding" or model_type == "multi_embedding":
        return model_list

    existing_model_list = get_models_by_tenant_factory_type(
        tenant_id, provider, model_type
    )

    if not model_list or not existing_model_list:
        return model_list

    # Create a mapping table for existing models for quick lookup.
    # Use add_repo_to_name so the lookup key matches the format used by
    # provider responses and downstream consumers. Naive `model_repo + "/" +
    # model_name` prepends a leading slash when model_repo is empty
    # (DashScope-style bare names like "glm-4.7" land with model_repo=""),
    # so "/glm-4.7" never matches the catalog's "glm-4.7" entry and the
    # merge silently no-ops -- the same wire-key bug fixed in
    # batch_create_models_for_tenant's delete loop.
    existing_model_map = {}
    for existing_model in existing_model_list:
        model_full_name = add_repo_to_name(
            model_repo=existing_model["model_repo"],
            model_name=existing_model["model_name"],
        )
        existing_model_map[model_full_name] = existing_model

    # Iterate through the model list, merge specified fields from existing models
    for model in model_list:
        if model.get("id") in existing_model_map:
            existing_model = existing_model_map[model.get("id")]
            for field in fields:
                if existing_model.get(field) is not None:
                    model[field] = existing_model.get(field)

    return model_list


def merge_existing_model_tokens(
    model_list: List[dict], tenant_id: str, provider: str, model_type: str
) -> List[dict]:
    """
    Merge existing model's max_tokens attribute into the model list.

    DEPRECATED: Use merge_existing_model_attributes instead.

    Args:
        model_list: List of models
        tenant_id: Tenant ID
        provider: Provider
        model_type: Model type

    Returns:
        List[dict]: Merged model list
    """
    return merge_existing_model_attributes(
        model_list, tenant_id, provider, model_type, ["max_tokens"]
    )


# Re-export provider classes for backward compatibility
__all__ = [
    "AbstractModelProvider",
    "SiliconModelProvider",
    "ModelEngineProvider",
    "prepare_model_dict",
    "merge_existing_model_tokens",
    "merge_existing_model_attributes",
    "get_provider_models",
    "get_model_engine_raw_url",
]
