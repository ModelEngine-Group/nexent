# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public identifiers and distribution names for supported execution cores."""

CORE_PACKAGES = {"smolagents": "smolagents", "jiuwen": "openjiuwen"}


def recorded_core(value: object) -> str | None:
    """Keep unknown and untrusted archive values out of execution metadata."""
    return str(value) if isinstance(value, str) and value in CORE_PACKAGES else None
