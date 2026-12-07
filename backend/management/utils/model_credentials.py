# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Credential filtering shared by public model response boundaries."""

from typing import Any


def sanitize_model_credentials(payload: Any) -> Any:
    """Recursively omit model credentials without changing internal records.

    Callers updating a model omit credentials to keep stored values. Model rows
    expose only configured-state flags so edit forms can render safe placeholders.
    """
    if isinstance(payload, list):
        return [sanitize_model_credentials(item) for item in payload]

    if isinstance(payload, dict):
        result = {
            key: sanitize_model_credentials(value)
            for key, value in payload.items()
            if key not in {"api_key", "access_token", "http_headers"}
        }
        if "model_id" in payload and "model_type" in payload:
            if "api_key" in payload:
                result["has_api_key"] = bool(payload["api_key"])
            if "access_token" in payload:
                result["has_access_token"] = bool(payload["access_token"])
        return result

    return payload
