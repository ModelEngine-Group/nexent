# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from infrastructure.local_tool_catalog import (
    describe_local_tools,
    get_local_tools_classes as get_local_tools_classes,
)


def get_local_tools_description_zh() -> dict:
    return describe_local_tools(get_local_tools_classes())
