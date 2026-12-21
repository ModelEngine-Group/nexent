# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Runtime connectivity checks for non-chat providers."""

from typing import Optional

import httpx
from contracts.constants.constants import DOCKER_INTERNAL_HOST, LOCALHOST_IP, LOCALHOST_NAME
from contracts.model.names import _embedding_url_candidates
from nexent.core import MessageObserver
from nexent.core.model_service.adapters.factory import build_adapter_fresh
from nexent.core.models.voice import VoiceProvider
from nexent.monitor import set_monitoring_operation

EMBEDDING_TYPES = {"embedding", "multi_embedding"}


async def _provider_catalog_connectivity_check(
    model_name, model_api_key, model_factory, base_url, ssl_verify, timeout,
):
    """For catalog-backed providers, try the configured endpoint before a billable generation."""
    if (model_factory or "").lower() not in {"dashscope", "tokenpony"} or not base_url:
        return False
    root = base_url.rstrip("/").removesuffix("/images/generations").removesuffix("/chat/completions")
    try:
        async with httpx.AsyncClient(verify=ssl_verify, timeout=timeout) as client:
            response = await client.get(
                f"{root}/models", headers={"Authorization": f"Bearer {model_api_key}"},
            )
            response.raise_for_status()
            rows = response.json().get("data")
            return isinstance(rows, list) and any(
                isinstance(row, dict) and str(row.get("id", "")).lower() == model_name.lower()
                for row in rows
            )
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


async def _image_generation_connectivity_check(
    model_name: str,
    base_url: str,
    api_key: str,
    ssl_verify: bool = True,
    timeout_seconds: Optional[float] = None,
) -> bool:
    """Probe an image-generation (vlm2) model via /images/generations.

    Image-generation models are not served on the chat-completions endpoint,
    so the shared VLM chat probe reports them as "model does not exist". A
    minimal real generation is the only reliable probe; each call produces
    one billable image, so the payload is kept as small as possible.
    """
    url = (base_url or "").rstrip("/")
    if not url.endswith("/images/generations"):
        url = f"{url}/images/generations"
    # Image generation is slower than chat; default well above the 5s used
    # by the chat-style probes.
    timeout = timeout_seconds if timeout_seconds else 60.0
    try:
        async with httpx.AsyncClient(verify=ssl_verify, timeout=timeout) as client:
            response = await client.post(
                url,
                json={"model": model_name, "prompt": "connectivity check"},
                headers={"Authorization": f"Bearer {api_key}"},
            )
        return response.status_code == 200
    except Exception:
        return False


async def _perform_connectivity_check(
    model_name: str,
    model_type: str,
    model_base_url: str,
    model_api_key: str,
    ssl_verify: bool = True,
    model_factory: Optional[str] = None,
    model_appid: Optional[str] = None,
    access_token: Optional[str] = None,
    display_name: Optional[str] = None,
    timeout_seconds: Optional[float] = None,
    temperature: Optional[float] = None,
    top_p: Optional[float] = None,
    extra_params: Optional[dict] = None,
) -> bool:
    """
    Perform specific model connectivity check
    Args:
        model_name: Model name
        model_type: Model type
        model_base_url: Model base URL
        model_api_key: API key
        ssl_verify: Whether to verify SSL certificates (default: True)
        display_name: Optional display name for monitoring
        timeout_seconds: Optional request timeout in seconds
    Returns:
        bool: Connectivity check result
    """
    if LOCALHOST_NAME in model_base_url or LOCALHOST_IP in model_base_url:
        model_base_url = model_base_url.replace(
            LOCALHOST_NAME, DOCKER_INTERNAL_HOST
        ).replace(LOCALHOST_IP, DOCKER_INTERNAL_HOST)

    effective_timeout = timeout_seconds if timeout_seconds else 5.0
    connectivity: bool

    if model_type in EMBEDDING_TYPES:
        is_multimodal = model_type == "multi_embedding"
        slot = "multiEmbedding" if is_multimodal else "embedding"
        adapter_config = {
            "api_key": model_api_key,
            "ssl_verify": ssl_verify,
            "model_type": model_type,
        }
        if is_multimodal:
            adapter_config["model_factory"] = model_factory
        # Try the normalized /embeddings endpoint first, then the URL as the
        # user gave it — aggregator URL quirks don't fail the probe on the
        # first candidate.
        for candidate_url in _embedding_url_candidates(model_base_url):
            emb = await build_adapter_fresh(
                {**adapter_config, "base_url": candidate_url},
                model_type,
                slot,
                None,
                model_name=model_name,
            ).dimension_check(timeout=effective_timeout)
            if len(emb) > 0 and len(emb[0]) > 0:
                return True
        return False
    elif model_type == "rerank":
        # Normalize the probe URL to the rerank endpoint — the form/base_url
        # passed in at verify time is usually the bare provider root (e.g.
        # https://api.siliconflow.cn/v1/), while the rerank adapter POSTs the
        # URL as-is, so a bare root would 404. Mirrors the URL munging that
        # prepare_model_dict applies when the model is SAVED, so probe-time
        # and save-time URLs agree:
        #   dashscope: compatible-mode/v1 -> api/v1 .../services/rerank/text-rerank/text-rerank
        #   others:    {root}/rerank
        # Already-normalized URLs (ending in /rerank or the dashscope path)
        # pass through untouched.
        rerank_url = (model_base_url or "").rstrip("/")
        if "dashscope" in rerank_url.lower() and "text-rerank" not in rerank_url:
            rerank_url = (
                rerank_url.replace("compatible-mode/v1", "api/v1").rstrip("/")
                + "/services/rerank/text-rerank/text-rerank"
            )
        elif (
            not rerank_url.lower().endswith("/rerank")
            and "text-rerank" not in rerank_url
        ):
            rerank_url = f"{rerank_url}/rerank"
        rerank_config = {
            "base_url": rerank_url,
            "api_key": model_api_key,
            "ssl_verify": ssl_verify,
        }
        if extra_params is not None:
            rerank_config["extra_params"] = extra_params
        connectivity = await build_adapter_fresh(
            rerank_config,
            "rerank",
            "rerank",
            None,
            model_name=model_name,
        ).health_check()
    elif model_type == "vlm2":
        # Image-generation models are served on /images/generations, not on
        # chat/completions — the shared VLM chat probe reports them as
        # "model does not exist". Try the free provider-catalog check first,
        # then probe the generation endpoint directly.
        if await _provider_catalog_connectivity_check(
            model_name, model_api_key, model_factory, model_base_url, ssl_verify, effective_timeout,
        ):
            return True
        connectivity = await _image_generation_connectivity_check(
            model_name=model_name,
            base_url=model_base_url,
            api_key=model_api_key,
            ssl_verify=ssl_verify,
            timeout_seconds=timeout_seconds,
        )
    elif model_type in ("vlm", "vlm3", "vlm4"):
        if await _provider_catalog_connectivity_check(
            model_name, model_api_key, model_factory, model_base_url, ssl_verify, effective_timeout,
        ):
            return True

        observer = MessageObserver()
        set_monitoring_operation("connectivity_check", display_name=display_name)
        vlm_config = {
            "base_url": model_base_url,
            "api_key": model_api_key,
            "ssl_verify": ssl_verify,
            "model_factory": model_factory,
        }
        if temperature is not None:
            vlm_config["temperature"] = temperature
        if top_p is not None:
            vlm_config["top_p"] = top_p
        if extra_params is not None:
            vlm_config["extra_params"] = extra_params
        connectivity = await build_adapter_fresh(
            vlm_config,
            "vlm",
            model_type,
            None,
            model_name=model_name,
            observer=observer,
            display_name=display_name,
        ).health_check()
    elif model_type == "stt":
        voice_service = VoiceProvider()

        # Determine STT provider based on model_factory
        use_volc = model_factory and model_factory.lower() in [
            "volc",
            "volcano",
            "volcengine",
            "火山引擎",
        ]

        if use_volc:
            # Use Volcano STT with appid and access_token
            connectivity = await voice_service.check_voice_connectivity(
                model_type="stt",
                stt_config={
                    "model_factory": model_factory,
                    "model": model_name,
                    "model_appid": model_appid,
                    "access_token": access_token,
                    "base_url": model_base_url,
                },
            )
        else:
            # Use Ali STT (default) with api_key and model name
            connectivity = await voice_service.check_voice_connectivity(
                model_type="stt",
                stt_config={
                    "api_key": model_api_key,
                    "base_url": model_base_url,
                    "model": model_name,
                },
            )
    elif model_type == "tts":
        voice_service = VoiceProvider()

        # Determine TTS provider based on model_factory
        use_volc = model_factory and model_factory.lower() in [
            "volcengine",
            "volcano",
            "volcengine",
            "火山引擎",
        ]

        if use_volc:
            # Use Volcano TTS with appid and access_token
            connectivity = await voice_service.check_voice_connectivity(
                model_type="tts",
                stt_config={
                    "model_factory": model_factory,
                    "model_appid": model_appid,
                    "access_token": access_token,
                    "base_url": model_base_url,
                },
            )
        else:
            # Use Ali TTS (default) with api_key and model name
            connectivity = await voice_service.check_voice_connectivity(
                model_type="tts",
                stt_config={
                    "api_key": model_api_key,
                    "base_url": model_base_url,
                    "model": model_name,
                },
            )
    else:
        raise ValueError(f"Unsupported model type: {model_type}")

    return connectivity
