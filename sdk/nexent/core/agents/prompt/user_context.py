# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Render locale-specific context added to user messages."""

import json
import re
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from ...prompts import load_prompt, render_prompt_text


@lru_cache(maxsize=2)
def _template(language: str) -> dict[str, Any]:
    return load_prompt(language, "agent/user_context")


def render_user_context(language: str, key: str, values: Mapping[str, Any] | None = None) -> str:
    """Render one SDK-owned message fragment with explicit runtime values."""
    template = _template(language)
    values = dict(values or {})
    workspace = ""
    if key == "current_time" and "query" in values:
        query, separator, path = values["query"].rpartition("\n\nRun workspace:")
        if separator:
            values["query"] = query
            workspace = separator + path
    return render_prompt_text(template[key], values) + workspace


def strip_reserved_metadata_keys(node: Any) -> Any:
    """Remove underscore-prefixed keys recursively without modifying the snapshot."""
    if isinstance(node, dict):
        cleaned: dict[str, Any] = {}
        for key, value in node.items():
            if isinstance(key, str) and key.startswith("_"):
                continue
            cleaned[key] = strip_reserved_metadata_keys(value)
        return cleaned
    if isinstance(node, list):
        return [strip_reserved_metadata_keys(item) for item in node]
    return node


def render_runtime_metadata(language: str, metadata: dict[str, Any]) -> str:
    """Render business metadata as untrusted data in a current user message."""
    serialized = json.dumps(
        strip_reserved_metadata_keys(metadata),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return render_user_context(language, "runtime_metadata", {"metadata": serialized})


CURRENT_TIME_MARKER = re.compile(
    r"\n\n\[(?:当前时间|Current time): [^\]\n]+\](?=\n\nRun workspace:|$)"
)


def has_current_time_marker(message: str) -> bool:
    """Detect the runtime marker after the request and before its workspace."""
    return bool(CURRENT_TIME_MARKER.search(message))


def strip_current_time_prefix(query: str | None) -> str | None:
    """Remove only the current runtime marker appended after the request."""
    if query:
        return CURRENT_TIME_MARKER.sub("", query, count=1)
    return query
