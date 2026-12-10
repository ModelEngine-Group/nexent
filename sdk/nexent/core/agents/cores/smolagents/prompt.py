# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Smolagents system sections and CodeAgent stage templates."""

from ....prompts import load_prompt, render_prompt_text
from ....tools.create_scheduled_task_tool import CreateScheduledTaskProposalTool
from ....tools.parallel_executor import ParallelExecutorTool
from ...context.models import ContextItemInput, ContextItemType
from ...prompt.policies import automation_tool_policy_item, with_automation_tool_policy


def _protocol(language, role):
    resource = load_prompt(language, "core/smolagents")
    sections = resource["system_sections"]
    if role == "managed":
        sections.update(resource["worker_sections"])
    return sections, resource["final_answer"]


def legacy_agent_template(language, role, template):
    """Reconstruct the full bundle contract for earlier SDK callers."""
    sections, final_answer = _protocol(language, role)
    return {
        **template,
        "system_sections": {
            **template["system_sections"],
            **load_prompt(language, "agent/execution_environment"),
            **sections,
        },
        "final_answer": final_answer,
    }


def protocol_context(sections, *, enable_planning, verification_enabled):
    """Create ordered execution sections without changing source context."""
    flow = sections["outline_execution"] + "\n" + sections["execution_flow"]
    if enable_planning:
        flow += "\n" + sections["planning_guidance"]
    values = [
        ("execution_flow", flow, 60, 20),
        ("final_answer_guidance", sections["final_answer_guidance"], 60, 25),
        ("code_norms", sections["outline_constraints"] + "\n" + sections["code_norms"], 20, 31),
    ]
    if verification_enabled:
        values.append(("self_verification_guidance", sections["self_verification_guidance"], 60, 24))
    return [
        ContextItemInput(
            id=f"system:{key}", type=ContextItemType.SYSTEM, content={"text": render_prompt_text(text, {}).strip()},
            source=(f"agent_prompt:{key}",), priority=priority,
            metadata={"authority": "platform", "layout_order": order},
        )
        for key, text, priority, order in values if text
    ]


def assemble_portable_prompt(config, items, language):
    """Complete the portable role mapping without changing the authorized Run snapshot."""
    stages = config.prompt_templates or {}
    if config.response_mode != "chat" or set(stages) not in ({"manager_agent"}, {"managed_agent"}):
        return config.prompt_templates, items
    role = "manager" if "manager_agent" in stages else "managed"
    sections, final_answer = _protocol(language, role)
    templates = {
        **stages,
        "system_prompt": "",
        "final_answer": final_answer,
        "planning": {"initial_plan": "", "update_plan_pre_messages": "", "update_plan_post_messages": ""},
    }
    if role == "manager":
        templates["managed_agent"] = {key: stages["manager_agent"][key] for key in ("task", "report")}
    return templates, [
        *items,
        *protocol_context(
            sections,
            enable_planning=config.enable_planning,
            verification_enabled=config.verification_config.enabled,
        ),
    ]



def skill_creator_stage_templates():
    """Suppress default CodeAgent instructions while keeping literal draft text in context."""
    return {
        "system_prompt": "",
        "planning": {"initial_plan": "", "update_plan_pre_messages": "", "update_plan_post_messages": ""},
        "managed_agent": {"task": "", "report": ""},
        "final_answer": {"pre_messages": "", "post_messages": "{{task}}"},
    }


def with_collaboration_examples(items, language):
    """Attach executable call examples only to authorized CodeAgent collaboration items."""
    collaboration_types = {ContextItemType.WORKER_AGENT, ContextItemType.EXTERNAL_AGENT}
    if not any(item.type in collaboration_types for item in items):
        return items
    examples = load_prompt(language, "core/smolagents")["resource_examples"]
    return [
        item.model_copy(update={"metadata": {**item.metadata, "usage_guidance": examples[item.type.value]}})
        if item.type.value in examples else item
        for item in items
    ]


def with_builtin_tool_protocols(items, language, tools):
    """Attach CodeAgent instructions for the visible built-in tools."""
    protocols = load_prompt(language, "core/smolagents")["builtin_tools"]
    if not any(item.type == ContextItemType.SYSTEM for item in items):
        # Direct SDK callers get their system prompt from CodeAgent's tool list.
        for tool in tools:
            if isinstance(tool, CreateScheduledTaskProposalTool):
                policy = automation_tool_policy_item(language, protocols["automation_proposal"])
                tool.description += "\n\n" + policy.content["text"]
            elif isinstance(tool, ParallelExecutorTool):
                tool.description += "\n\n" + protocols["parallel_executor"]
        return items

    automation = protocols["automation_proposal"] if any(
        isinstance(tool, CreateScheduledTaskProposalTool) for tool in tools
    ) else None
    projected = with_automation_tool_policy(items, language, automation)
    if any(isinstance(tool, ParallelExecutorTool) for tool in tools):
        projected.append(ContextItemInput(
            id="system:parallel_executor_protocol", type=ContextItemType.SYSTEM,
            content={"text": protocols["parallel_executor"]},
            source=("runtime:parallel_executor_protocol",), priority=60,
            metadata={"authority": "platform", "layout_order": 35},
        ))
    return projected
