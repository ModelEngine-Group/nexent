# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Run fixture operations inside the Management image under test."""

import hashlib
import json
import os
from pathlib import Path
import sys

from sqlalchemy import select

from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.skill_execution_records import read_tool_skill_pairs
from infrastructure.system_configuration.runtime import load_system_configuration
from management.db.models import AgentInfo, SkillInfo, SkillInstance, ToolInfo, ToolInstance

TENANT = "upgrade-pilot"
OTHER = "upgrade-neighbor"
PACKAGE = "search-web-tavily"
TOOL = 70001
AGENT = 71001
NEIGHBOR = 71002
ACTOR = "fixture-owner"


def seed():
    from management.services.skill.transfer import install_skills_from_zip_for_tenant

    with get_db_session() as db:
        db.add(SkillInfo(tenant_id=TENANT, skill_name=PACKAGE, source="custom", skill_content="Customer copy"))
    alias = PACKAGE + "_1"
    assert install_skills_from_zip_for_tenant([PACKAGE], TENANT, ACTOR) == [alias]
    assert install_skills_from_zip_for_tenant([PACKAGE], OTHER, ACTOR) == [PACKAGE]

    secret = os.environ["OFFICIAL_REHEARSAL_DUMMY_TOOL_KEY"]
    with get_db_session() as db:
        skills = {
            (skill.tenant_id, skill.skill_name): skill.skill_id
            for skill in db.scalars(select(SkillInfo).where(SkillInfo.tenant_id.in_([TENANT, OTHER])))
        }
        db.add(AgentInfo(agent_id=AGENT, tenant_id=TENANT, version_no=2, created_by=ACTOR))
        db.flush()
        db.add_all([
            ToolInfo(tool_id=TOOL, name="tavily_search", author=TENANT, source="local", is_available=True,
                     params=[{"name": "tavily_api_key", "type": "string", "optional": False},
                             {"name": "max_results", "type": "integer", "optional": True},
                             {"name": "image_filter", "type": "boolean", "optional": True}]),
            AgentInfo(agent_id=AGENT, tenant_id=TENANT, version_no=0, created_by=ACTOR),
            AgentInfo(agent_id=NEIGHBOR, tenant_id=OTHER, version_no=0, created_by=ACTOR),
            SkillInstance(agent_id=AGENT, version_no=0, skill_id=skills[(TENANT, alias)],
                          tenant_id=TENANT, enabled=True,
                          config_values={"tavily_api_key": secret, "max_results": 2, "image_filter": False}),
            SkillInstance(agent_id=AGENT, version_no=2, skill_id=skills[(TENANT, PACKAGE)],
                          tenant_id=TENANT, enabled=True, config_values={"max_results": 7}),
            SkillInstance(agent_id=NEIGHBOR, version_no=0, skill_id=skills[(OTHER, PACKAGE)],
                          tenant_id=OTHER, enabled=True, config_values={"max_results": 3}),
            ToolInstance(agent_id=AGENT, version_no=2, tool_id=TOOL, tenant_id=TENANT, enabled=True,
                         params={"tavily_api_key": secret, "max_results": 7}),
        ])
    print(json.dumps({"agent_id": AGENT, "skill_id": skills[(TENANT, alias)], "tool_id": TOOL}))


def edit():
    from contracts.tool import ToolInstanceInfoRequest
    from management.services.skill.shared_tool import save_scoped_tool

    result = save_scoped_tool(
        ToolInstanceInfoRequest(tool_id=TOOL, agent_id=AGENT, enabled=True, params={"max_results": 9}),
        TENANT, ACTOR,
    )
    assert result["config_source"] == "tool"
    assert result["tool_instance"]["params"] == {"max_results": 9, "image_filter": False}
    assert "tavily_api_key" in result["configured_fields"]
    print(json.dumps(result))


def read():
    (instance, binding), = read_tool_skill_pairs(AGENT, 0, TENANT)
    values = instance["config_values"]
    with get_db_session() as db:
        tools = list(db.scalars(select(ToolInstance).where(
            ToolInstance.agent_id == AGENT, ToolInstance.tenant_id == TENANT, ToolInstance.version_no == 0,
        )))
        assert len(tools) <= 1
        tool_values = {key: value for key, value in tools[0].params.items() if key != "tavily_api_key"} if tools else {}
        has_tool_key = bool(tools and tools[0].params.get("tavily_api_key"))
    root = Path(os.environ["SKILLS_PATH"]) / TENANT / (PACKAGE + "_1")
    print(json.dumps({
        "values": {key: value for key, value in values.items() if key != "tavily_api_key"},
        "legacy_contains_key": "tavily_api_key" in values,
        "tool_ids": binding["tool_ids"],
        "tool_values": tool_values,
        "has_tool_key": has_tool_key,
        "files": {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in sorted(root.rglob("*")) if path.is_file()},
    }))


if __name__ == "__main__":
    load_system_configuration()
    {"seed": seed, "edit": edit, "read": read}[sys.argv[1]]()
