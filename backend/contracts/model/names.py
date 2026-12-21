# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from typing import Any, Dict, List


def split_repo_name(full_name: str):
    """
    Split model_name into model_repo and model_name
    """
    parts = full_name.split("/")
    if len(parts) > 1:
        return "/".join(parts[:-1]), parts[-1]
    return "", full_name


def sort_models_by_id(model_list: List[dict]) -> List[dict]:
    """
    Sort model list by the first letter of id

    Args:
        model_list: List of models

    Returns:
        List[dict]: Sorted model list
    """
    if isinstance(model_list, list):
        model_list.sort(
            key=lambda m: str((m.get("id") if isinstance(m, dict) else m) or "")[
                :1
            ].lower(),
            reverse=False,
        )
    return model_list


def get_model_name_from_config(model_config: Dict[str, Any]) -> str:
    """Get model name from model id"""
    if model_config is None:
        return ""
    # Quick-config entries may omit model_repo; treat it as an empty repo.
    model_repo = model_config.get("model_repo") or ""
    model_name = model_config.get("model_name") or model_config.get("modelName") or ""
    if not model_repo:
        return model_name
    return f"{model_repo}/{model_name}"


def _normalize_embedding_url(base_url: str) -> str:
    """Append /embeddings suffix to base_url if not already present.

    For embedding and multimodal embedding models, the base_url should contain /embeddings.
    If the user provides a base URL without the endpoint (e.g., https://api.jina.ai/v1),
    this function normalizes it to include /embeddings (e.g., https://api.jina.ai/v1/embeddings).
    """
    if not base_url or "/embeddings" in base_url:
        return base_url
    return f"{base_url.rstrip('/')}/embeddings"


def _embedding_url_candidates(base_url: str) -> list[str]:
    """Ordered URLs to probe: the /embeddings endpoint first, then the URL as given."""
    if not base_url:
        return []
    normalized = _normalize_embedding_url(base_url)
    return [normalized] if normalized == base_url else [normalized, base_url]
