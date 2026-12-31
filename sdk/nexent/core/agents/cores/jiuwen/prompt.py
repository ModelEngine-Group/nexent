# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Select Jiuwen guidance from the abilities and evidence of the current run."""

import re

from nexent.core.agents.prompt.clarification import child_information_policy
from nexent.core.agents.prompt.policies import CURRENT_TASK_GUIDANCE, response_style_guidance
from nexent.core.agents.sandbox.config import SandboxLevel
from nexent.core.prompts import load_prompt, render_prompt_text


def contains_retrieval_evidence(value) -> bool:
    text = str(value)
    return "reference_mark" in text or re.search(r"\[\[[a-z]\d+\]\]", text) is not None


def executor_guidance(language, sandbox, *, workspace):
    """Describe the actual executor rather than trusting a prepared legacy prompt."""
    environment = load_prompt(language, "agent/execution_environment")
    if sandbox is None or sandbox.level == SandboxLevel.LOCAL:
        from smolagents.local_python_executor import BASE_BUILTIN_MODULES

        additional = sandbox.extra_kwargs.get("additional_authorized_imports", []) if sandbox else []
        imports = ", ".join(f"`{name}`" for name in sorted(set(BASE_BUILTIN_MODULES) | set(additional)))
        return render_prompt_text(environment["restricted_python_execution"], {"authorized_imports": imports})
    if workspace:
        return environment["sandbox_workspace_guidance"]
    return ""


def run_behavior(language, *, is_subagent, creator, file_links, retrieval, upload_tool=None, download_tool=None):
    sections = [CURRENT_TASK_GUIDANCE]
    if is_subagent:
        sections.append(child_information_policy(language))
    if not creator:
        execution = load_prompt(language, "cores/jiuwen/chat")
        if upload_tool:
            sections.append(render_prompt_text(execution["file_delivery"], {"upload_tool": upload_tool}))
        if download_tool:
            sections.append(render_prompt_text(execution["file_download"], {"download_tool": download_tool}))
        sections.append(response_style_guidance(language, file_links=file_links, retrieval=retrieval))
    return "\n\n".join(sections)
