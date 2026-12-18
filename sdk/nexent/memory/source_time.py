# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Render Memory time as metadata without editing the underlying content."""

def source_time_label(source_turn_time: str | None) -> str:
    """Return the known original turn time, including its UTC offset."""
    return f"Source turn time: {source_turn_time}" if source_turn_time else ""
