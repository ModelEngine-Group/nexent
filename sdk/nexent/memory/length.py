# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Character limits shared by the Agent memory write paths."""

AGENT_MEMORY_TARGET_CHARS = 1000
AGENT_MEMORY_LENGTH_TOLERANCE_PERCENT = 5
AGENT_MEMORY_MAX_CHARS = (
    AGENT_MEMORY_TARGET_CHARS + AGENT_MEMORY_TARGET_CHARS * AGENT_MEMORY_LENGTH_TOLERANCE_PERCENT // 100
)


class AgentMemoryLengthError(ValueError):
    """An Agent memory exceeds the accepted length."""


def validate_agent_memory_length(content: str) -> None:
    if len(content) > AGENT_MEMORY_MAX_CHARS:
        raise AgentMemoryLengthError(
            f"Agent memory must contain at most {AGENT_MEMORY_MAX_CHARS} characters (received {len(content)})."
        )
