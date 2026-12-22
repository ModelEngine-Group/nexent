# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execution inputs must come from the host, including isolated snapshot roots."""

import pytest

from nexent.core.agents.orchestration.skill_tools import build_fixed_skill_tools
from nexent.core.agents.prompt.selection import resolve_prompt_runtime_flags


@pytest.mark.parametrize("root", [None, "/snapshots/run-7"])
def test_authorized_snapshot_precedes_host_skill_path(root):
    skills = [{"name": "report", "skill_id": 12, "_snapshot_root": root}]
    tools = build_fixed_skill_tools(7, "tenant", 2, skills, skills_path="/host/skills")
    script = next(tool for tool in tools if tool.name == "run_skill_script")
    assert script.params["local_skills_dir"] == (root or "/host/skills")
    assert script.params["isolated_skills_root"] is bool(root)
    assert script.params["authorized_skill_names"] == ["report"]


@pytest.mark.parametrize("level,local", [("local", True), ("docker", False), ("kubernetes", False)])
def test_sandbox_policy_uses_caller_configuration(level, local):
    _, actual = resolve_prompt_runtime_flags({}, sandbox_level=level)
    assert actual is local
