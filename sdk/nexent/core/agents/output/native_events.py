# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Identify native Jiuwen events in live streams and persisted history."""


def is_runtime_event(event):
    return (event.get("schema_version") == 1 and event.get("runtime_mode") == "native_agent"
            and event.get("agent_core") == "jiuwen")
