# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify official web search clients through published Agent and Workbench runs."""

import json
from contextlib import contextmanager
from pathlib import Path

import pytest
from exa_py import Exa
from fastapi import FastAPI, Request
from linkup import LinkupClient
from sqlalchemy import delete, inspect, select
from sqlalchemy.orm import sessionmaker

from contracts.constants import environment
from contracts.skill import SkillInstanceInfoRequest
from infrastructure.rdb.client import db_client
from infrastructure.rdb.mcp_execution_records import ToolInfo, ToolInstance
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillInstance
from management.api.agent import agent as agent_api
from management.db.models import AgentRelation
from management.services.agent import core_policy, versions
from management.services.skill import service, shared_tool, transfer
from management.services.tool.discovery import get_local_tools
from model_controls.runtime import runtime_fixture, serve_fixture
from nexent.core.tools import exa_search_tool, linkup_search_tool
from runtime.agentos import persisted_agent_preparation, prepared_evaluation

CASE_ID = "SKILL-OFFICIAL-WEB-SEARCH-D3-001"
ASSETS = Path(__file__).resolve().parents[3] / "deploy/docker/assets/official-skills-zip"
QUERY = "Controlled official web search"
KEY = "official-web-search-local-fixture"
ANSWER = "OFFICIAL_SEARCH_COMPLETE"
TITLE = "OWNED_WEB_RESULT_"
AUTH = {"Authorization": "Bearer fixture-creator"}
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3")]


@contextmanager
def search_provider(provider):
    """Respond over the actual client protocol and capture only safe observations."""
    calls = []
    app = FastAPI()

    @app.post("/search")
    async def search(request: Request):
        body = await request.json()
        if provider == "exa":
            calls.append({
                "query": body.get("query"),
                "limit": body.get("numResults"),
                "authenticated": request.headers.get("x-api-key") == KEY,
            })
            count = body.get("numResults", 4)
            return {"results": [
                {"id": str(index), "title": f"{TITLE}{index}", "url": f"https://fixture.invalid/{index}",
                 "text": f"Exa fixture {index}", "extras": {"imageLinks": []}}
                for index in range(1, count + 1)
            ]}

        calls.append({
            "query": body.get("q"), "depth": body.get("depth"),
            "output_type": body.get("outputType"), "include_images": body.get("includeImages"),
            "authenticated": request.headers.get("authorization") == f"Bearer {KEY}",
        })
        return {"results": [
            {"type": "text", "name": f"{TITLE}{index}", "url": f"https://fixture.invalid/{index}",
             "content": f"Linkup fixture {index}", "favicon": ""}
            for index in range(1, 5)
        ]}

    with serve_fixture(app) as url:
        yield url, calls


def drive_search(runtime, tool_name, **request):
    def reply(body):
        if not body.get("stream"):
            return "Search fixture"
        if f"{TITLE}1" in json.dumps(body["messages"]):
            return f"<final_answer>{ANSWER}</final_answer>"
        if body.get("tools"):
            return {"content": "", "tool_calls": [{
                "id": "official-web-search", "type": "function",
                "function": {"name": tool_name, "arguments": json.dumps({"query": QUERY})},
            }]}
        return f"<code>print({tool_name}(query={QUERY!r}))</code>"

    runtime.provider.responder = reply
    return runtime.client.post("/api/agent/run", headers=AUTH, json={
        "query": "Search using the configured official Skill.", "agent_id": runtime.agent_id,
        "model_id": runtime.models["selected-B"], "history": [], "is_debug": False, **request,
    })


def assert_search_results(response, run, wire, core, tool_name, limit):
    assert response.status_code == 200, response.text
    assert ANSWER in response.text, response.text
    assert response.headers.get("conversation_id")
    executed = run.agent_config
    assert executed.agent_core == core
    tool, = [item for item in executed.tools if item.name == tool_name]
    assert tool.params["max_results"] == limit and tool.params["image_filter"] is False
    model_input = json.dumps(wire)
    assert all(f"{TITLE}{index}" in model_input for index in range(1, limit + 1))
    assert all(f"{TITLE}{index}" not in model_input for index in range(limit + 1, 5))
    assert KEY not in response.text and KEY not in model_input


def verify_published_search(monkeypatch, tmp_path, core, provider, record_property):
    tool_name = f"{provider}_search"
    package = f"search-web-{provider}"
    for module in (core_policy, persisted_agent_preparation, prepared_evaluation, environment):
        monkeypatch.setattr(module, "NEXENT_AGENT_CORE", core)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setattr(environment, "CONTAINER_SKILLS_PATH", str(tmp_path))
    monkeypatch.setattr(transfer, "OFFICIAL_SKILLS_ZIP_PATH", str(ASSETS))
    monkeypatch.setattr(service.SkillService, "_local_skills_dir", lambda self, tenant_id=None: str(tmp_path / tenant_id))
    monkeypatch.setattr(service.SkillService, "_resolve_local_skills_dir_for_overlay", lambda self: None)

    with search_provider(provider) as (url, calls), runtime_fixture(monkeypatch) as runtime:
        if provider == "exa":
            monkeypatch.setattr(exa_search_tool, "Exa", lambda api_key: Exa(api_key=api_key, base_url=url))
        else:
            monkeypatch.setattr(linkup_search_tool, "LinkupClient", lambda api_key: LinkupClient(api_key=api_key, base_url=url))
        tenant, owner, agent = runtime.storage["tenant"], runtime.storage["owner"], runtime.agent_id
        sessions = runtime.storage["sessions"]
        monkeypatch.setattr(db_client, "session_maker", sessionmaker(bind=runtime.storage["engine"]))
        for module in (service, shared_tool, versions):
            monkeypatch.setattr(module, "get_db_session", sessions)
        monkeypatch.setattr(agent_api, "record_security_event", lambda *args, **kwargs: None)
        runtime.client.app.include_router(agent_api.agent_config_router, prefix="/api")

        with sessions() as db:
            db.execute(delete(AgentRelation).where(AgentRelation.parent_agent_id == agent))
            spec = next(tool for tool in get_local_tools() if tool.name == tool_name)
            row = ToolInfo(**{key: value for key, value in spec.model_dump().items() if key in ToolInfo.__table__.columns},
                           author=tenant, is_available=True)
            db.add(row)
            db.flush()
            tool_id = row.tool_id

        assert transfer.install_skills_from_zip_for_tenant([package], tenant, owner) == [package]
        with sessions() as db:
            definition = db.scalars(select(SkillInfo).where(SkillInfo.tenant_id == tenant, SkillInfo.skill_name == package)).one()
            assert definition.official_package["name"] == package
            skill_id = definition.skill_id

        skill_service = service.SkillService(tenant_id=tenant)
        skill_service.create_or_update_skill_instance(SkillInstanceInfoRequest(
            skill_id=skill_id, agent_id=agent,
            config_values={f"{provider}_api_key": KEY, "max_results": 2, "image_filter": False},
        ), tenant, owner)
        published = runtime.client.post(f"/api/agent/{agent}/publish", json={"version_name": "web search"}, headers=AUTH)
        assert published.status_code == 200, published.text
        version = published.json()["version_no"]
        assert version > 0
        skill_service.create_or_update_skill_instance(SkillInstanceInfoRequest(
            skill_id=skill_id, agent_id=agent, config_values={"max_results": 1},
        ), tenant, owner)

        response = drive_search(runtime, tool_name, version_no=version)
        assert_search_results(response, runtime.runs[-1], runtime.provider.wire, core, tool_name, 2)
        expected = {"query": QUERY, "authenticated": True}
        if provider == "exa":
            expected["limit"] = 2
        else:
            expected.update(depth="standard", output_type="searchResults", include_images=True)
        assert calls == [expected]

        first_workbench_turn = len(runtime.provider.wire)
        workbench = drive_search(runtime, tool_name, entrypoint="workbench", workbench={
            "mode": "generic_chat", "skill_mounts": [{"skill_id": skill_id, "config_values": {
                f"{provider}_api_key": KEY, "max_results": 3, "image_filter": False,
            }}],
        })
        assert '"type": "workbench_config_resolved"' in workbench.text
        assert_search_results(workbench, runtime.runs[-1], runtime.provider.wire[first_workbench_turn:], core, tool_name, 3)
        assert runtime.runs[-1].agent_config.origin == "SYSTEM"
        workbench_expected = {**expected, "limit": 3} if provider == "exa" else expected
        assert calls == [expected, workbench_expected]

        with sessions() as db:
            snapshots = db.scalars(select(ToolInstance).where(ToolInstance.tool_id == tool_id)).all()
            assert len(snapshots) == 2
            assert all(item.agent_id == agent for item in snapshots)
            assert {item.version_no: item.params["max_results"] for item in snapshots} == {0: 1, version: 2}
            assert all(item.enabled and item.params[f"{provider}_api_key"] == KEY for item in snapshots)
            shared = db.scalars(select(SkillInstance).where(SkillInstance.skill_id == skill_id)).all()
            assert {item.version_no for item in shared} == {0, version} and len(shared) == 2
            assert all(item.agent_id == agent and item.enabled and item.uses_shared_tool_config
                       and item.config_values is None for item in shared)

        record_property("provider_contract", json.dumps({
            "package": package, "core": core, "version": version,
            "published_chat": {"results": 2, "request": calls[0]},
            "workbench": {"results": 3, "request": calls[1]},
        }))

    assert not inspect(runtime.storage["engine"]).has_schema(runtime.storage["schema"])
    assert not runtime.provider.thread.is_alive()


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_exa_search_uses_published_tool_config(monkeypatch, tmp_path, core, record_property):
    verify_published_search(monkeypatch, tmp_path, core, "exa", record_property)


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_linkup_search_uses_published_tool_config(monkeypatch, tmp_path, core, record_property):
    verify_published_search(monkeypatch, tmp_path, core, "linkup", record_property)
