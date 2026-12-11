# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Default Agent prompt resources and visible-tool policy."""

import json
from collections.abc import Iterable, Mapping

from contracts.constants.constants import LANGUAGE
from contracts.constants.environment import NEXENT_SANDBOX_DEFAULT_LEVEL
from nexent.core.agents.contracts.config import AgentVerificationConfig
from nexent.core.agents.prompt import AgentPromptBundle
from nexent.core.agents.prompt.meta import load_generation_template


def load_agent_prompt_bundle(
    *,
    is_manager: bool,
    language: str,
    template_override: Mapping | None = None,
    portable: bool = False,
) -> AgentPromptBundle:
    """Select a YAML template and delegate its contract validation to the SDK."""
    role = "manager" if is_manager else "managed"
    if language not in {"zh", "en"}:
        raise ValueError("unsupported Agent prompt language")
    return AgentPromptBundle.from_resource(
        role=role,
        language=language,
        template_override=template_override,
        portable=portable,
    )


def load_default_generation_prompt(language: str) -> dict[str, str]:
    """Load the SDK default resource without tenant storage or private overrides."""
    selected_language = "en" if language == "en" else "zh"
    return {
        key.lower(): value
        for key, value in load_generation_template(selected_language).items()
        if isinstance(value, str)
    }


def should_enable_memory_tool_policy(tool_names: Iterable[str]) -> bool:
    """Enable memory guidance only for a final visible store tool."""
    return "store_memory" in set(tool_names)


AUTOMATION_TOOL_NAME = "create_scheduled_task_proposal"


def should_enable_automation_tool_policy(tool_names: Iterable[str]) -> bool:
    """Enable proposal guidance only for a final visible proposal tool."""
    return AUTOMATION_TOOL_NAME in set(tool_names)


def localized_system_prompt(snapshot: dict, language: str) -> str:
    """Select a frozen platform prompt; legacy plain-text snapshots remain readable."""
    prompt = str(snapshot.get("prompt") or "")
    if snapshot.get("agent_origin") == "SYSTEM":
        try:
            variants = json.loads(prompt)
        except (TypeError, ValueError):
            return prompt
        if isinstance(variants, dict) and set(variants) == {"zh", "en"}:
            return str(variants["en" if language == LANGUAGE["EN"] else "zh"])
    return prompt


def resolve_prompt_runtime_flags(
    agent_info: dict, *, sandbox_level: str = NEXENT_SANDBOX_DEFAULT_LEVEL,
) -> tuple[AgentVerificationConfig, bool]:
    """Resolve prompt gates from Backend-owned configuration facts."""
    verification_config = AgentVerificationConfig.model_validate(
        agent_info.get("verification_config") or {}
    )
    is_local_python_executor = sandbox_level.strip().lower() == "local"
    return verification_config, is_local_python_executor


def filter_agent_prompt_tools(tools, snapshot):
    """Apply the persisted visibility policy when composing prompt context."""
    prompt_tools = {tool.name: tool for tool in tools}
    if snapshot is None:
        return prompt_tools

    from nexent.core.tools.prompt_registry import (
        PromptToolPolicySnapshot,
        filter_effective_prompt_tools,
    )

    policy = PromptToolPolicySnapshot.from_mapping(snapshot)
    return dict(filter_effective_prompt_tools(
        prompt_tools,
        enabled=set(policy.enabled),
        allowed=set(policy.allowed),
        system_default_hidden=set(policy.system_default_hidden),
        policy_version=policy.policy_version,
        tool_schema_version=policy.tool_schema_version,
    ).tools)
