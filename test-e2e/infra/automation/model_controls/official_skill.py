# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Real Agent and Workbench setup for the official Skill provider cases."""

import json
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import delete, inspect, select
from sqlalchemy.orm import sessionmaker

from contracts.constants import environment
from contracts.agent.skill import SkillInstanceInfoRequest
from infrastructure.rdb.client import db_client
from infrastructure.rdb.mcp_execution_records import ToolInfo
from infrastructure.rdb.skill_execution_records import SkillInfo
from management.api.agent import configuration as agent_api
from management.db.models import AgentRelation
from management.services.agent.preparation import core_policy
from management.services.agent import versions
from management.services.skill import service, shared_tool, transfer
from management.services.tool.discovery import get_local_tools
from model_controls.runtime import runtime_fixture
from runtime.agentos.prepared import persisted_agent as persisted_agent_preparation
from runtime.agentos.prepared import evaluation as prepared_evaluation

ASSETS = Path(__file__).resolve().parents[4] / "deploy/docker/assets/official-skills-zip"
AUTH = {"Authorization": "Bearer fixture-creator"}
ANSWER = "OFFICIAL_TOOL_COMPLETE"


@contextmanager
def official_skill_runtime(monkeypatch, skill_root, core):
    for module in (core_policy, persisted_agent_preparation, prepared_evaluation, environment):
        monkeypatch.setattr(module, "NEXENT_AGENT_CORE", core)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setattr(environment, "CONTAINER_SKILLS_PATH", str(skill_root))
    monkeypatch.setattr(transfer, "OFFICIAL_SKILLS_ZIP_PATH", str(ASSETS))
    monkeypatch.setattr(service.SkillService, "_local_skills_dir",
                        lambda self, tenant_id=None: str(skill_root / (tenant_id or self.tenant_id)))
    monkeypatch.setattr(service.SkillService, "_resolve_local_skills_dir_for_overlay", lambda self: None)
    with runtime_fixture(monkeypatch) as runtime:
        monkeypatch.setattr(db_client, "session_maker", sessionmaker(bind=runtime.storage["engine"]))
        for module in (service, shared_tool, versions):
            monkeypatch.setattr(module, "get_db_session", runtime.storage["sessions"])
        monkeypatch.setattr(agent_api, "record_security_event", lambda *args, **kwargs: None)
        runtime.client.app.include_router(agent_api.agent_config_router, prefix="/api")
        with runtime.storage["sessions"]() as db:
            db.execute(delete(AgentRelation).where(AgentRelation.parent_agent_id == runtime.agent_id))
        yield runtime

    assert not inspect(runtime.storage["engine"]).has_schema(runtime.storage["schema"])
    assert not runtime.provider.thread.is_alive()


def install_official_skill(runtime, package, tool_name):
    tenant, owner = runtime.storage["tenant"], runtime.storage["owner"]
    with runtime.storage["sessions"]() as db:
        spec = next(tool for tool in get_local_tools() if tool.name == tool_name)
        columns = {key: value for key, value in spec.model_dump().items() if key in ToolInfo.__table__.columns}
        row = ToolInfo(**columns, author=tenant, is_available=True)
        db.add(row)
        db.flush()
        tool_id = row.tool_id

    assert transfer.install_skills_from_zip_for_tenant([package], tenant, owner) == [package]
    with runtime.storage["sessions"]() as db:
        definition = db.scalars(select(SkillInfo).where(
            SkillInfo.tenant_id == tenant, SkillInfo.skill_name == package,
        )).one()
        assert definition.skill_name == package and definition.source == "official"
        return definition.skill_id, tool_id


def save_official_skill(runtime, skill_id, params):
    tenant, owner = runtime.storage["tenant"], runtime.storage["owner"]
    service.SkillService(tenant_id=tenant).create_or_update_skill_instance(SkillInstanceInfoRequest(
        skill_id=skill_id, agent_id=runtime.agent_id, config_values=params,
    ), tenant, owner)


def publish_official_agent(runtime):
    result = runtime.client.post(
        f"/api/agent/{runtime.agent_id}/publish", json={"version_name": "official Skill"}, headers=AUTH,
    )
    assert result.status_code == 200, result.text
    version = result.json()["version_no"]
    assert version > 0
    return version


def run_official_tool(runtime, tool_name, arguments, result_marker, **request):
    """Drive one tool attempt when no success marker is expected."""
    code_arguments = ", ".join(f"{parameter}={value!r}" for parameter, value in arguments.items())
    tool_requested = False

    def reply(body):
        nonlocal tool_requested
        if not body.get("stream"):
            return "Official Skill fixture"
        completed = tool_requested if result_marker is None else result_marker in json.dumps(body["messages"])
        if completed:
            return f"<final_answer>{ANSWER}</final_answer>"
        tool_requested = True
        if body.get("tools"):
            return {"content": "", "tool_calls": [{
                "id": "official-skill-call", "type": "function",
                "function": {"name": tool_name, "arguments": json.dumps(arguments)},
            }]}
        return f"<code>print({tool_name}({code_arguments}))</code>"

    first_turn = len(runtime.provider.wire)
    runtime.provider.responder = reply
    response = runtime.client.post("/api/agent/run", headers=AUTH, json={
        "query": "Search using the configured official Skill.", "agent_id": runtime.agent_id,
        "model_id": runtime.models["selected-B"], "history": [], "is_debug": False, **request,
    })
    assert response.status_code == 200, response.text
    assert ANSWER in response.text, response.text
    assert response.headers.get("conversation_id")
    return response, runtime.runs[-1].agent_config, runtime.provider.wire[first_turn:]
