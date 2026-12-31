# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Normalize reasoning controls declared by a model profile."""

from typing import Optional


def reasoning_controls(capability: Optional[dict]) -> list[dict]:
    """Return the declared reasoning controls in a backward-compatible shape."""
    if not isinstance(capability, dict) or capability.get("status") != "supported":
        return []
    declared = capability.get("controls")
    if isinstance(declared, list) and declared:
        return [control for control in declared if isinstance(control, dict)]
    levels = capability.get("levels") or []
    if levels:
        return [{"type": "effort", "values": list(levels)}]
    if capability.get("control") == "toggle":
        return [{"type": "toggle"}]
    return []
