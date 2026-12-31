# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Skill config reading tool."""
import logging
from copy import deepcopy
import os
from typing import Any, Callable, Dict, Optional

import yaml

from smolagents.tools import Tool

logger = logging.getLogger(__name__)


class ReadSkillConfigTool(Tool):
    """Tool for reading the config.yaml file of a skill directory."""

    name = "read_skill_config"
    description = "Read config.yaml from a tenant-scoped skill directory."
    inputs = {
        "skill_name": {"type": "string", "description": "Name of the skill whose config should be read."},
    }
    output_type = "string"

    def __init__(
        self,
        local_skills_dir: Optional[str] = None,
        agent_id: Optional[int] = None,
        tenant_id: Optional[str] = None,
        version_no: int = 0,
        config_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
        authorized_skill_names: Optional[list[str]] = None,
        isolated_skills_root: bool = False,
        prepare_skill: Callable[[str], None] | None = None,
    ):
        """Initialize the tool with local skills directory and agent context.

        Args:
            local_skills_dir: Path to local skills storage.
            agent_id: Agent ID for filtering available skills in error messages.
            tenant_id: Tenant ID for filtering available skills in error messages.
            version_no: Version number for filtering available skills.
            config_overrides: Effective per-agent values keyed by skill name.
        """
        super().__init__()
        self.local_skills_dir = local_skills_dir
        self.agent_id = agent_id
        self.tenant_id = tenant_id
        self.version_no = version_no
        self.prepare_skill = prepare_skill
        if isolated_skills_root and (not local_skills_dir or not tenant_id or authorized_skill_names is None):
            raise ValueError("An isolated skill config tool requires a tenant, root and authorized names")
        self.isolated_skills_root = isolated_skills_root
        self.config_overrides = deepcopy(config_overrides or {})
        self.authorized_skill_names = (
            frozenset(authorized_skill_names) if authorized_skill_names is not None else None
        )

    def execute(self, skill_name: str) -> str:
        """Read the config.yaml file from a skill directory.

        Args:
            skill_name: Name of the skill (e.g., "skill-creator")

        Returns:
            JSON-serialized dict of the config file, or an error message.
        """
        if self.authorized_skill_names is not None:
            if skill_name not in self.authorized_skill_names:
                return "[Error] Skill access is not authorized"
            if not self.isolated_skills_root:
                import json
                return json.dumps(self.config_overrides.get(skill_name, {}), ensure_ascii=False, indent=2)

        if not skill_name:
            return "[Error] skill_name is required"
        if self.prepare_skill is not None:
            try:
                self.prepare_skill(skill_name)
            except PermissionError as error:
                return f"[Error] {error}"

        if self.isolated_skills_root:
            from nexent.skills.paths import resolve_skill_path

            tenant_dir = os.path.join(self.local_skills_dir, self.tenant_id)
            skill_dir = resolve_skill_path(tenant_dir, skill_name, allowed_root=self.local_skills_dir)
            config_path = resolve_skill_path(
                tenant_dir, skill_name, "config", "config.yaml", allowed_root=self.local_skills_dir,
            )
        else:
            from nexent.skills import SkillManager

            manager = SkillManager(self.local_skills_dir)
            skill_dir = manager.resolve_skill_dir(skill_name, tenant_id=self.tenant_id)
            config_path = os.path.join(skill_dir, "config", "config.yaml")

        if not os.path.isdir(skill_dir):
            return f"[Error] Skill directory not found: {skill_name}"

        if not os.path.isfile(config_path):
            return f"[Error] config.yaml not found in skill: {skill_name}"

        try:
            with open(config_path, "r", encoding="utf-8") as f:
                raw_config: Any = yaml.safe_load(f)

            if raw_config is None:
                raw_config = {}

            if not isinstance(raw_config, dict):
                return f"[Error] config.yaml must contain a YAML dictionary, got {type(raw_config).__name__}"

            effective_config = dict(raw_config)
            effective_config.update(self.config_overrides.get(skill_name) or {})

            import json
            return json.dumps(effective_config, ensure_ascii=False, indent=2)
        except yaml.YAMLError as e:
            return f"[Error] Failed to parse config.yaml: {e}"
        except Exception as e:
            return f"[Error] Failed to read config.yaml: {e}"

    def forward(self, skill_name: str) -> str:
        """Read tenant-scoped skill configuration."""
        return self.execute(skill_name)


def _uncached_read_skill_config_tool(
    local_skills_dir: Optional[str] = None,
    agent_id: Optional[int] = None,
    tenant_id: Optional[str] = None,
    version_no: int = 0,
    config_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
) -> ReadSkillConfigTool:
    """Get or create the read skill config tool instance.

    Args:
        local_skills_dir: Path to local skills storage.
        agent_id: Agent ID for filtering available skills in error messages.
        tenant_id: Tenant ID for filtering available skills in error messages.
        version_no: Version number for filtering available skills.

    Returns:
        Tool instance cached by tenant_id for tenant isolation.
    """
    return ReadSkillConfigTool(
        local_skills_dir,
        agent_id,
        tenant_id,
        version_no,
        config_overrides,
    )


def _read_skill_config_without_context(skill_name: str) -> str:
    """Read the config.yaml file from a skill directory.

    Use this tool to read configuration variables (such as temporary file paths)
    needed for skill creation workflows.

    Args:
        skill_name: Name of the skill whose config.yaml to read (e.g., "skill-creator")

    Returns:
        JSON string containing the parsed config.yaml contents as a dictionary.

    Examples:
        # Read the config for skill-creator to get temp_skill path
        read_skill_config("skill-creator")
        # Returns: {"path": {"temp_skill": "/mnt/nexent/skills/tmp/"}}
    """
    tool_instance = _uncached_read_skill_config_tool()
    return tool_instance.execute(skill_name)
