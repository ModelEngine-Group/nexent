# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Run the actual official Tavily Tool through signed preparation and both Core executors."""

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import requests
from sqlalchemy import delete, inspect, select
from sqlalchemy.orm import sessionmaker
from tavily import TavilyClient

from contracts.constants import environment
from contracts.skill import SkillInstanceInfoRequest
from contracts.tool import ToolInstanceInfoRequest
from infrastructure.rdb.client import db_client
from infrastructure.rdb.mcp_execution_records import ToolInfo, ToolInstance
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillInstance, SkillToolRelation
from management.db.models import AgentRelation
from management.db.tool.repository import create_or_update_tool_by_tool_info
from management.services.agent import core_policy
from management.services.skill import service, shared_tool, transfer
from management.services.tool.discovery import get_local_tools
from model_controls.runtime import runtime_fixture
from nexent.core.tools import tavily_search_tool
from runtime.agentos import persisted_agent_preparation, prepared_evaluation

PACKAGE = "search-web-tavily"
TOOL = "tavily_search"
FIXTURE_KEY = "tvly-ephemeral-fixture"
QUERY = "controlled search query"
ROOT = Path(__file__).resolve().parents[3]
pytestmark = [pytest.mark.case_id("SKILL-OFFICIAL-TAVILY-D3-001"), pytest.mark.stage("D3")]


@contextmanager
def search_provider():
    """Serve controlled search results and record non-sensitive request observations."""
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((
                self.path, body["query"], body["max_results"], bool(body.get("include_images")),
                self.headers.get("Authorization") == f"Bearer {FIXTURE_KEY}",
            ))
            payload = json.dumps({
                "results": [{
                    "title": "Search proof", "url": "https://fixture.invalid/",
                    "content": "OWNED_PROVIDER_OBSERVATION", "score": 0.9,
                }],
                "images": [],
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{srv.server_port}", calls
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()

def run_debug_search(runtime):
    """Ask the selected Core to call Tavily once through the actual debug route."""
    count = 0

    def reply(body):
        nonlocal count
        if not body.get("stream"):
            return "Fixture"
        count += 1
        if count == 1:
            if body.get("tools"):
                return {"content": "", "tool_calls": [{
                    "id": "official-fixture-call",
                    "type": "function",
                    "function": {"name": TOOL, "arguments": json.dumps({"query": QUERY})},
                }]}
            return f"<code>print({TOOL}(query={QUERY!r}))</code>"
        return "<final_answer>SEARCH_COMPLETE</final_answer>"

    runtime.provider.responder = reply
    return runtime.post("/api/agent/run", is_debug=True, version_no=0)

@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_tavily_runtime(monkeypatch, tmp_path, core):
    for module in (core_policy, persisted_agent_preparation, prepared_evaluation, environment):
        monkeypatch.setattr(module, "NEXENT_AGENT_CORE", core)
    root = tmp_path / "skills"
    monkeypatch.setattr(environment, "CONTAINER_SKILLS_PATH", str(root))
    monkeypatch.setattr(transfer, "OFFICIAL_SKILLS_ZIP_PATH", str(ROOT / "deploy/docker/assets/official-skills-zip"))
    monkeypatch.setattr(service.SkillService, "_local_skills_dir", lambda self, tenant_id=None: str(root / tenant_id))
    monkeypatch.setattr(service.SkillService, "_resolve_local_skills_dir_for_overlay", lambda self: None)
    with search_provider() as (url, calls), requests.Session() as session, runtime_fixture(monkeypatch) as runtime:
        session.trust_env = False
        monkeypatch.setattr(tavily_search_tool, "TavilyClient", lambda api_key: TavilyClient(api_key=api_key, api_base_url=url, session=session))
        tenant, owner, agent = runtime.storage["tenant"], runtime.storage["owner"], runtime.agent_id
        monkeypatch.setattr(db_client, "session_maker", sessionmaker(bind=runtime.storage["engine"]))
        monkeypatch.setattr(service, "get_db_session", runtime.storage["sessions"])
        monkeypatch.setattr(shared_tool, "get_db_session", runtime.storage["sessions"])
        with runtime.storage["sessions"]() as db:
            db.execute(delete(AgentRelation).where(AgentRelation.parent_agent_id == agent))
            spec = next(tool for tool in get_local_tools() if tool.name == TOOL)
            row = ToolInfo(**{key: value for key, value in spec.model_dump().items() if key in ToolInfo.__table__.columns},
                           author=tenant, is_available=True)
            db.add(row)
            db.flush()
            tool_id = row.tool_id
            legacy = SkillInfo(
                skill_name=PACKAGE, tenant_id=tenant, skill_description="Legacy Tavily Skill", source="official",
                created_by=owner, ingroup_permission="PRIVATE",
            )
            db.add(legacy)
            db.flush()
            skill_id = legacy.skill_id
            db.add(SkillInstance(skill_id=skill_id, tenant_id=tenant, agent_id=agent, version_no=0,
                                 enabled=True, config_values={}))
        legacy_dir = root / tenant / PACKAGE
        legacy_dir.mkdir(parents=True)
        (legacy_dir / "SKILL.md").write_text(
            f"---\nname: {PACKAGE}\ndescription: Legacy Tavily Skill\n---\nLegacy fixture.\n",
            encoding="utf-8",
        )
        baseline = run_debug_search(runtime)
        assert baseline.status_code == 200, baseline.text
        assert TOOL not in {tool.name for tool in runtime.runs[-1].agent_config.tools}
        assert calls == []

        create_or_update_tool_by_tool_info(ToolInstanceInfoRequest(
            tool_id=tool_id, agent_id=agent, enabled=True,
            params={"tavily_api_key": FIXTURE_KEY, "max_results": 4, "image_filter": False},
        ), tenant, owner)
        explicit = run_debug_search(runtime)
        assert explicit.status_code == 200 and "SEARCH_COMPLETE" in explicit.text
        assert [tool.name for tool in runtime.runs[-1].agent_config.tools].count(TOOL) == 1
        assert calls == [("/search", QUERY, 4, True, True)]

        with runtime.storage["sessions"]() as db:
            db.scalar(select(SkillInstance).where(SkillInstance.skill_id == skill_id)).enabled = False
            db.scalar(select(ToolInstance).where(ToolInstance.tool_id == tool_id,
                                                 ToolInstance.agent_id == agent)).enabled = False
        installed, = transfer.install_skills_from_zip_for_tenant([PACKAGE], tenant, owner)
        assert installed != PACKAGE
        with runtime.storage["sessions"]() as db:
            row = db.scalar(select(SkillInfo).where(SkillInfo.tenant_id == tenant, SkillInfo.skill_name == installed))
            assert row.official_package["name"] == PACKAGE
            skill_id = row.skill_id
            relation, = db.scalars(select(SkillToolRelation).where(SkillToolRelation.skill_id == skill_id))
            assert relation.tool_id == tool_id
        service.SkillService(tenant_id=tenant).create_or_update_skill_instance(SkillInstanceInfoRequest(
            skill_id=skill_id, agent_id=agent, config_values={"tavily_api_key": FIXTURE_KEY, "max_results": 7, "image_filter": False},
        ), tenant, owner)
        with runtime.storage["sessions"]() as db:
            bound, = db.scalars(select(ToolInstance).where(ToolInstance.agent_id == agent, ToolInstance.version_no == 0))
            assert bound.tool_id == tool_id and bound.enabled and bound.params["max_results"] == 7
        response = run_debug_search(runtime)
        assert response.status_code == 200, response.text
        assert "SEARCH_COMPLETE" in response.text
        assert calls == [("/search", QUERY, 4, True, True), ("/search", QUERY, 7, True, True)]
        executed = runtime.runs[-1].agent_config
        assert executed.agent_core == core
        tavily, = [tool for tool in executed.tools if tool.name == TOOL]
        assert tavily.params["max_results"] == 7 and tavily.params["image_filter"] is False
        assert FIXTURE_KEY not in response.text and FIXTURE_KEY not in json.dumps(runtime.provider.wire)
        with runtime.storage["sessions"]() as db:
            bound, = db.scalars(select(ToolInstance).where(ToolInstance.agent_id == agent, ToolInstance.version_no == 0))
            assert bound.tool_id == tool_id and bound.enabled and bound.params["max_results"] == 7
            installed_skill, = db.scalars(select(SkillInstance).where(
                SkillInstance.agent_id == agent, SkillInstance.enabled.is_(True), SkillInstance.version_no == 0,
            ))
            assert installed_skill.skill_id == skill_id and installed_skill.uses_shared_tool_config
            assert installed_skill.config_values is None
    assert not inspect(runtime.storage["engine"]).has_schema(runtime.storage["schema"])
    assert not runtime.provider.thread.is_alive()
