# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compatibility imports for the shared Agent prompt catalog."""

from infrastructure.agent_prompt_catalog import (
    AUTOMATION_TOOL_NAME as AUTOMATION_TOOL_NAME,
    load_agent_prompt_bundle as load_agent_prompt_bundle,
    load_default_generation_prompt as load_default_generation_prompt,
    should_enable_automation_tool_policy as should_enable_automation_tool_policy,
    should_enable_memory_tool_policy as should_enable_memory_tool_policy,
)
