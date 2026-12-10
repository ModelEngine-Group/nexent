# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Render the call protocol for the platform-owned NL2Agent workflow."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from nexent.core.agents.context import ContextItemInput


NL2AGENT_PROMPT_ID = "system:nl2agent_prompt"
GENERATION_ACTIONS = {
    "declare_creation_goal": (
        "Only the new name has been saved. Read the request and call nl2a_read_generation_context "
        "with goal=complete for full creation or goal=partial for a name-only edit."
    ),
    "prepare": "Follow the verified draft state. Initialize the name only if missing, then save the description.",
    "save_description": "The name is saved. Call nl2a_save_agent_draft_fields with only the description next.",
    "discover_resources": "Discover resources needed by the original request. If none are needed, generate the Prompt.",
    "prepare_search_queries": "Call nl2a_discover_requirements with search_queries for the returned requirement IDs.",
    "verify_resources": "Call nl2a_discover_requirements without arguments if needed and verify its current batch.",
    "show_resource_card": "Call nl2a_show_resource_card to resolve whether the user needs a resource confirmation.",
    "generate_prompt": "Read trusted bound resources with nl2a_read_generation_context and save the Prompt separately.",
    "finalize": "Save any missing greeting_message and example_questions, then validate the completed draft.",
    "validate": "Call nl2a_validate_agent_generation_complete now and wait for its actual result.",
}


def nl2agent_protocol(
    items: Iterable[ContextItemInput], language: str, mode: Literal["native", "smolagents", "jiuwen"]
) -> ContextItemInput | None:
    from nexent.core.agents.context import ContextItemInput, ContextItemType
    from nexent.core.prompts import load_prompt, render_prompt_text

    creator = next((item for item in items if item.type == ContextItemType.SYSTEM
                    and item.id == NL2AGENT_PROMPT_ID and item.metadata.get("authority") == "platform"), None)
    names = creator.metadata.get("creator_tools") if creator is not None else None
    if not isinstance(names, dict):
        return None

    language = "zh" if language == "zh" else "en"
    core = "jiuwen" if mode == "native" else mode
    template = load_prompt(language, f"cores/{core}/nl2agent")
    if mode == "native":
        sections = (template["native"], render_prompt_text(template["native_examples"], names))
    else:
        shared = load_prompt(language, "cores/shared/nl2agent")
        sections = (shared["text"], template[f"{mode}_final"], render_prompt_text(shared["text_examples"], names))
    return ContextItemInput(
        id="system:nl2agent_protocol",
        type=ContextItemType.SYSTEM,
        content={"text": "\n\n".join(sections)},
        source=("core:nl2agent",),
        priority=100,
        metadata={"authority": "platform", "layout_order": 0},
    )
