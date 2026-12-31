# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Prepare model endpoints and submit checks with the authenticated caller."""

from typing import Any, Dict, Optional, Tuple

from agentos.model_probe import ConnectionProbe, DimensionProbe, ProfileProbe
from contracts.constants.constants import DOCKER_INTERNAL_HOST, LOCALHOST_IP, LOCALHOST_NAME
from contracts.model.names import _embedding_url_candidates, get_model_name_from_config

DASHSCOPE_MODEL_FACTORY = "dashscope"
SILICONFLOW_MODEL_FACTORY = "silicon"
EMBEDDING_TYPES = {"embedding", "multi_embedding"}


def _infer_model_factory(
    model_type: str, base_url: str, current_factory: Optional[str] = None
) -> Optional[str]:
    """Infer model_factory from base_url if not already set or is generic.

    For embedding/multi_embedding, recognizes dashscope and siliconflow URLs.
    For other types (VLM), uses extended inference so tokenpony URLs can be
    recognized for catalog healthcheck.
    """
    # Embedding types: infer from base_url host
    if model_type in EMBEDDING_TYPES:
        if "dashscope" in base_url.lower():
            return DASHSCOPE_MODEL_FACTORY
        if "siliconflow" in base_url.lower():
            return (
                SILICONFLOW_MODEL_FACTORY  # stored as "silicon" for catalog consistency
            )
        return current_factory

    from management.services.model.provider_url import pick_provider_from_base_url

    return pick_provider_from_base_url(base_url) or current_factory


async def submit_probe(check, *, user_id, tenant_id):
    from management.services.model.runtime_api import _model_client

    return await _model_client().probe_model(check, user_id, tenant_id)


async def probe_model_profile(profile, key, *, http_headers, user_id, tenant_id):
    if profile.identity.tenant_id != tenant_id:
        raise ValueError("Model profile tenant does not match the authenticated actor")
    check = ProfileProbe(profile=profile.model_dump(mode="json"), key=key, http_headers=http_headers)
    result = await submit_probe(check, user_id=user_id, tenant_id=tenant_id)
    return {"ok": result.ok, "error": result.error}


async def check_endpoint(check: ConnectionProbe | DimensionProbe, *, user_id, tenant_id):
    """Preserve the endpoint fallback only after a completed negative probe."""
    result = await submit_probe(check, user_id=user_id, tenant_id=tenant_id)
    if result.ok or result.error or not check.ssl_verify:
        return result, False
    retry = check.model_copy(update={"ssl_verify": False})
    result = await submit_probe(retry, user_id=user_id, tenant_id=tenant_id)
    return result, result.ok


async def embedding_dimension_check(model_config: dict, *, user_id, tenant_id):
    check = DimensionProbe(
        model_name=get_model_name_from_config(model_config),
        model_type=model_config["model_type"],
        model_base_url=model_config["base_url"],
        model_api_key=model_config.get("api_key"),
        ssl_verify=model_config.get("ssl_verify", True),
        model_factory=_infer_model_factory(
            model_config["model_type"], model_config["base_url"], model_config.get("model_factory")
        ),
        timeout_seconds=model_config.get("timeout_seconds"),
        extra_params=model_config.get("extra_params"),
    )
    result, _ = await check_endpoint(check, user_id=user_id, tenant_id=tenant_id)
    return result.dimension if result.ok else None


async def resolve_embedding_base_url(
    model_data: Dict[str, Any], *, user_id, tenant_id,
) -> Tuple[Optional[str], Optional[int]]:
    """Return the first candidate URL that served embeddings, plus its dimension.

    Returns (None, None) when no candidate answered.
    """
    base_url = model_data.get("base_url") or ""
    if LOCALHOST_NAME in base_url or LOCALHOST_IP in base_url:
        base_url = base_url.replace(LOCALHOST_NAME, DOCKER_INTERNAL_HOST).replace(
            LOCALHOST_IP, DOCKER_INTERNAL_HOST
        )
    for candidate_url in _embedding_url_candidates(base_url):
        dimension = await embedding_dimension_check(
            {**model_data, "base_url": candidate_url}, user_id=user_id, tenant_id=tenant_id
        )
        if dimension is not None:
            return candidate_url, dimension
    return None, None
