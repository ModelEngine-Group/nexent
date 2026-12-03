# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Project authorized Creator tool and Skill records inside Runtime."""

import logging

from contracts.constants import environment
from nexent.skills import SkillManager

from infrastructure.local_tool_catalog import get_local_tools_description_zh, project_catalog_tool
from infrastructure.nl2agent_catalog import build_creator_catalog
from infrastructure.skill_local_config import SkillConfigPaths, overlay_skill_config_files
from infrastructure.skill_yaml import _parse_skill_params_from_config_bytes, _parse_skill_schema_from_yaml_bytes
from infrastructure.skill_yaml_cache import skill_yaml_cache

logger = logging.getLogger(__name__)


def project_creator_catalog(records: dict, tenant_id: str) -> list[dict]:
    descriptions = get_local_tools_description_zh() if records["tool_catalog"] else {}
    tools = [project_catalog_tool(tool, descriptions) for tool in records["tool_catalog"]]
    skills = records["skill_catalog"]
    if skills and environment.CONTAINER_SKILLS_PATH:
        root = environment.CONTAINER_SKILLS_PATH
        directory = SkillManager(base_skills_dir=root).resolve_tenant_dir(tenant_id=tenant_id)
        paths = SkillConfigPaths(directory, allowed_root=root)
        skills = [
            overlay_skill_config_files(
                skill, paths.files_for(skill["name"]), cache=skill_yaml_cache,
                parse_config=_parse_skill_params_from_config_bytes, parse_schema=_parse_skill_schema_from_yaml_bytes,
                logger=logger,
            ) for skill in skills
        ]
    return build_creator_catalog(
        tools, skills, records["mcp_names"], policy=records["policy"], enable_aidp=environment.ENABLE_AIDP_KNOWLEDGE,
    )
