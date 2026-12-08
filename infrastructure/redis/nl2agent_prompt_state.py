# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared Redis scope and pending guard for generated Agent prompts."""

from dataclasses import dataclass

from infrastructure.redis.nl2agent_state import (
    ResourceScope,
    ResourceStateError,
    read_resource_state,
)


@dataclass(frozen=True)
class PromptScope(ResourceScope):
    suffix: str = "pending"

    @property
    def key(self):
        return super().key.replace("nl2agent:resources:", "nl2agent:prompts:") + ":" + self.suffix


def prompt_key(scope, suffix="pending"):
    return PromptScope(scope.tenant_id, scope.user_id, scope.agent_id,
                       scope.conversation_id, scope.run_id, suffix)


async def require_no_pending(scope, *, read_state=read_resource_state):
    state = await read_state(prompt_key(scope))
    if (state and state.get("conversation_id") == scope.conversation_id
            and state.get("status") in {"pending", "applying"}):
        raise ResourceStateError("prompt_confirmation_required")
