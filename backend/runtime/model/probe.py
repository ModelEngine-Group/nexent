# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run authenticated model probes without writing tenant configuration."""

import asyncio
import logging
from typing import Optional

from agentos.model_probe import DimensionProbe, ProbeResult, ProfileProbe
from contracts.constants import environment
from nexent.core.model_service.adapters.factory import build_adapter_fresh
from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile
from nexent.core.models.voice_errors import (
    VOICE_TIMEOUT_ERRORS, STTConnectionException, TTSConnectionException, propagate_voice_transport_errors,
)
from nexent.monitor import set_monitoring_context
from runtime.model.health import _perform_connectivity_check
from runtime.model.inference import ModelAccessError
from runtime.model.profile_probe import probe_model_profile

PROBE_TIMEOUT_SECONDS = 175


async def execute_probe(envelope, actor):
    try:
        check = envelope.open(actor, environment.JWT_SECRET)
    except ValueError:
        raise ModelAccessError(422, "MODEL_INVALID_PROBE") from None
    set_monitoring_context(user_id=actor.user_id, tenant_id=actor.tenant_id)
    try:
        async with asyncio.timeout(PROBE_TIMEOUT_SECONDS):
            if isinstance(check, ProfileProbe):
                profile = ResolvedModelProfile.model_validate(check.profile)
                if profile.identity.tenant_id != actor.tenant_id:
                    raise ModelAccessError(403, "MODEL_FORBIDDEN")
                result = await probe_model_profile(profile, check.key, http_headers=check.http_headers)
                return ProbeResult(**result)
            params = check.model_dump(exclude={"kind"})
            if isinstance(check, DimensionProbe):
                dimension = await _embedding_dimension_check(**params)
                return ProbeResult(ok=bool(dimension), dimension=dimension or None)
            if check.model_type not in {"stt", "tts"}:
                return ProbeResult(ok=await _perform_connectivity_check(**params))
            try:
                with propagate_voice_transport_errors():
                    return ProbeResult(ok=await _perform_connectivity_check(**params))
            except (STTConnectionException, TTSConnectionException) as exc:
                if isinstance(exc.__cause__, VOICE_TIMEOUT_ERRORS):
                    raise ModelAccessError(504, "MODEL_TIMEOUT") from None
                if isinstance(exc.__cause__, ConnectionError):
                    raise ModelAccessError(502, "MODEL_REQUEST_FAILED") from None
                # A completed voice rejection must not trigger the TLS fallback.
                return ProbeResult(ok=False, error={"category": "voice_connection_failed"})
    except TimeoutError:
        logging.getLogger(__name__).warning("model_probe_timeout kind=%s threshold_seconds=%s",
                                            check.kind, PROBE_TIMEOUT_SECONDS)
        raise ModelAccessError(504, "MODEL_TIMEOUT") from None


async def _embedding_dimension_check(
    model_name: str,
    model_type: str,
    model_base_url: str,
    model_api_key: str,
    ssl_verify: bool = True,
    model_factory: Optional[str] = None,
    timeout_seconds: Optional[float] = None,
    extra_params: Optional[dict] = None,
):
    effective_timeout = timeout_seconds if timeout_seconds else 5.0

    if model_type == "embedding":
        adapter_config = {
            "base_url": model_base_url,
            "api_key": model_api_key,
            "ssl_verify": ssl_verify,
            "model_type": "embedding",
        }
        if extra_params is not None:
            adapter_config["extra_params"] = extra_params
        embedding = await build_adapter_fresh(
            adapter_config,
            "embedding",
            "embedding",
            None,
            model_name=model_name,
        ).dimension_check(timeout=effective_timeout)
        if len(embedding) > 0:
            return len(embedding[0])
        logging.warning(
            f"Embedding dimension check for {model_name} gets empty response"
        )
        return 0
    elif model_type == "multi_embedding":
        adapter_config = {
            "model_factory": model_factory,
            "base_url": model_base_url,
            "api_key": model_api_key,
            "ssl_verify": ssl_verify,
            "model_type": "multi_embedding",
        }
        if extra_params is not None:
            adapter_config["extra_params"] = extra_params
        embedding = await build_adapter_fresh(
            adapter_config,
            "multi_embedding",
            "multiEmbedding",
            None,
            model_name=model_name,
        ).dimension_check(timeout=effective_timeout)
        if (
            isinstance(embedding, list)
            and len(embedding) > 0
            and isinstance(embedding[0], list)
        ):
            return len(embedding[0])
        logging.warning(
            f"Embedding dimension check for {model_name} gets unexpected response: {type(embedding)}"
        )
        return 0
    else:
        raise ValueError(f"Unsupported model type: {model_type}")
