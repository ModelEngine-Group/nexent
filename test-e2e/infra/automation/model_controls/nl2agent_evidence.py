# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Decode tool results printed by the controlled text-protocol model."""

import ast
import json


def tool_receipt(content: str) -> dict | None:
    try:
        value = json.loads(content)
    except (ValueError, TypeError):
        # Text tools can print a Python dict when the SDK returns structured data.
        try:
            value = ast.literal_eval(content.strip())
        except (AttributeError, SyntaxError, ValueError, TypeError):
            return None
    if isinstance(value, dict) and value.get("status") in {"success", "error"}:
        return value
    return None
