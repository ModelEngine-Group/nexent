# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Model-facing completion instructions shared by the Skill creator adapters."""

from collections.abc import Iterable

from nexent.core.agents.context.models import ContextItemInput, ContextItemType
from nexent.core.prompts import load_prompt


NL2SKILL_PROMPT_ID = "system:nl2skill_prompt"


def nl2skill_protocol(items: Iterable[ContextItemInput], language: str) -> ContextItemInput | None:
    """Select the completion contract for the platform-owned Skill creator."""
    if not any(item.type == ContextItemType.SYSTEM and item.id == NL2SKILL_PROMPT_ID
               and item.metadata.get("authority") == "platform" for item in items):
        return None

    return ContextItemInput(
        id="system:nl2skill_protocol",
        type=ContextItemType.SYSTEM,
        content={"text": load_prompt("zh" if language == "zh" else "en", "cores/shared/artifact")["termination"]},
        source=("core:artifact",),
        priority=100,
        metadata={"authority": "platform", "layout_order": 0},
    )
