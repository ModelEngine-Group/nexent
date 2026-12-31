# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Locale fallback helpers for tool descriptions owned outside the SDK."""

from typing import Any, Optional, Tuple


def _text(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def _non_blank(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and value.strip() else None


def tool_description_values(tool: Any) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Return raw ``(description, description_zh, description_en)`` values from an object or mapping."""
    if isinstance(tool, dict):
        return (
            _text(tool.get("description")),
            _text(tool.get("description_zh")),
            _text(tool.get("description_en")),
        )
    return (
        _text(getattr(tool, "description", None)),
        _text(getattr(tool, "description_zh", None)),
        _text(getattr(tool, "description_en", None)),
    )


def resolve_tool_descriptions(tool: Any) -> Tuple[Optional[str], Optional[str]]:
    """Return effective ``(English, Chinese)`` descriptions with locale fallback."""
    description, description_zh, description_en = tool_description_values(tool)
    english = _non_blank(description_en) or _non_blank(description) or _non_blank(description_zh)
    chinese = _non_blank(description_zh) or _non_blank(description) or _non_blank(description_en)
    return english or None, chinese or None


def select_tool_description(tool: Any, language: str = "en") -> str:
    """Select the prompt-facing description for ``language`` with locale fallback."""
    english, chinese = resolve_tool_descriptions(tool)
    selected = chinese if language == "zh" else english
    return selected or ""
