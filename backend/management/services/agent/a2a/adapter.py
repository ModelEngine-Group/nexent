# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""A2A protocol adapter exports for Management callers."""

from contracts.a2a import A2AExecutionContext
from infrastructure.agent_output.a2a import A2AAgentAdapter, a2a_agent_adapter

__all__ = ["A2AAgentAdapter", "A2AExecutionContext", "a2a_agent_adapter"]
