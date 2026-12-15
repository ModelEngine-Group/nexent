# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Project authorized Creator tool and Skill records inside Runtime."""

import logging
import os

from contracts.constants import environment
from nexent.skills.paths import resolve_contained_path, validate_path_component

from infrastructure.local_tool_catalog import (
    get_local_tools_description_zh,
    project_catalog_tool,
)
from infrastructure.nl2agent_catalog import build_creator_catalog
from infrastructure.official_skill_packages import (
    OFFICIAL_TOOL_PACKAGES,
    is_official_tool_skill,
    installed_manifest_exists,
    read_official_declaration,
)
from infrastructure.nl2agent_installable_catalog import (
    filter_installable_catalog,
    project_installable_catalog,
)
from infrastructure.rdb.nl2agent_installable_records import (
    read_creator_installable_records,
)
from infrastructure.skill_local_config import (
    SkillConfigPaths,
    overlay_skill_config_files,
)
from infrastructure.skill_yaml import (
    _parse_skill_params_from_config_bytes,
    _parse_skill_schema_from_yaml_bytes,
)
from infrastructure.skill_yaml_cache import skill_yaml_cache

logger = logging.getLogger(__name__)


def project_creator_catalog(records: dict, tenant_id: str) -> list[dict]:
    descriptions = get_local_tools_description_zh() if records["tool_catalog"] else {}
    tools = [project_catalog_tool(tool, descriptions) for tool in records["tool_catalog"]]
    skills = records["skill_catalog"]
    if skills and environment.CONTAINER_SKILLS_PATH:
        root = environment.CONTAINER_SKILLS_PATH
        directory = resolve_contained_path(root, validate_path_component(tenant_id))
        paths = SkillConfigPaths(directory, allowed_root=root)
        skills = [
            ({**skill, "official_manifest_available": installed_manifest_exists(directory, skill["name"])}
             if is_official_tool_skill(skill.get("source"), skill.get("name")) else overlay_skill_config_files(
                skill, paths.files_for(skill["name"]), cache=skill_yaml_cache,
                parse_config=_parse_skill_params_from_config_bytes, parse_schema=_parse_skill_schema_from_yaml_bytes,
                logger=logger,
             )) for skill in skills
        ]
    return build_creator_catalog(
        tools, skills, records["mcp_names"], policy=records["policy"], enable_aidp=environment.ENABLE_AIDP_KNOWLEDGE,
    )


def load_installable_catalog(agent_id: int, tenant_id: str, user_id: str) -> list[dict]:
    try:
        entries = sorted(os.listdir(environment.OFFICIAL_SKILLS_ZIP_PATH))
    except OSError:
        logger.warning("Could not list official Creator skill archives")
        entries = []
    archive_names = [entry[:-4] for entry in entries if entry.lower().endswith(".zip") and len(entry) > 4]
    official, skills, mcps, policy = read_creator_installable_records(agent_id, tenant_id, user_id, archive_names)
    eligible = []
    for row in official:
        name = row["name"]
        if name in OFFICIAL_TOOL_PACKAGES:
            declaration = read_official_declaration(environment.OFFICIAL_SKILLS_ZIP_PATH, name)
            if declaration is None:
                continue
            row = {**row, **declaration}
        eligible.append(row)
    return filter_installable_catalog(project_installable_catalog(eligible, skills, mcps), policy)
