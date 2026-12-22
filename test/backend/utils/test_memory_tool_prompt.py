# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from nexent.core.agents.prompt.selection import (
    should_enable_memory_tool_policy,
)


def test_ut_be_fps_013_store_memory_enables_policy():
    assert should_enable_memory_tool_policy(["search_memory", "store_memory"])
