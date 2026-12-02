# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Credential filtering shared by public model response boundaries."""

from typing import Any


def sanitize_model_credentials(payload: Any) -> Any:
    """Recursively omit model credentials without changing internal records.

    Callers updating a model can omit api_key to keep its stored value. Neither
    the credential nor its configured presence is returned in model responses.
    """
    if isinstance(payload, list):
        return [sanitize_model_credentials(item) for item in payload]

    if isinstance(payload, dict):
        return {
            key: sanitize_model_credentials(value)
            for key, value in payload.items()
            if key not in {"api_key", "http_headers"}
        }

    return payload
