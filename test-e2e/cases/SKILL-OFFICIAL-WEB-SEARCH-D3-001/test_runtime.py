# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify official web search clients through published Agent and Workbench runs."""

import json
from contextlib import contextmanager

import pytest
from exa_py import Exa
from fastapi import FastAPI, Request
from linkup import LinkupClient
from sqlalchemy import select

from infrastructure.rdb.mcp_execution_records import ToolInstance
from infrastructure.rdb.skill_execution_records import SkillInstance
from model_controls.official_skill import (
    install_official_skill, official_skill_runtime, publish_official_agent, run_official_tool, save_official_skill,
)
from model_controls.runtime import serve_fixture
from nexent.core.tools import exa_search_tool, linkup_search_tool

CASE_ID = "SKILL-OFFICIAL-WEB-SEARCH-D3-001"
QUERY = "Controlled official web search"
KEY = "official-web-search-local-fixture"
TITLE = "OWNED_WEB_RESULT_"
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


def assert_search_results(response, executed, wire, core, tool_name, limit):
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
    with search_provider(provider) as (url, calls), official_skill_runtime(monkeypatch, tmp_path, core) as runtime:
        if provider == "exa":
            monkeypatch.setattr(exa_search_tool, "Exa", lambda api_key: Exa(api_key=api_key, base_url=url))
        else:
            monkeypatch.setattr(
                linkup_search_tool, "LinkupClient", lambda api_key: LinkupClient(api_key=api_key, base_url=url),
            )
        agent = runtime.agent_id
        skill_id, tool_id = install_official_skill(runtime, package, tool_name)
        save_official_skill(runtime, skill_id, {f"{provider}_api_key": KEY, "max_results": 2, "image_filter": False})
        version = publish_official_agent(runtime)
        save_official_skill(runtime, skill_id, {"max_results": 1})

        response, executed, wire = run_official_tool(
            runtime, tool_name, {"query": QUERY}, f"{TITLE}1", version_no=version,
        )
        assert_search_results(response, executed, wire, core, tool_name, 2)
        expected = {"query": QUERY, "authenticated": True}
        if provider == "exa":
            expected["limit"] = 2
        else:
            expected.update(depth="standard", output_type="searchResults", include_images=True)
        assert calls == [expected]

        workbench_config = {
            "mode": "generic_chat", "skill_mounts": [{"skill_id": skill_id, "config_values": {
                f"{provider}_api_key": KEY, "max_results": 3, "image_filter": False,
            }}],
        }
        workbench, executed, wire = run_official_tool(
            runtime, tool_name, {"query": QUERY}, f"{TITLE}1", entrypoint="workbench", workbench=workbench_config,
        )
        assert '"type": "workbench_config_resolved"' in workbench.text
        assert_search_results(workbench, executed, wire, core, tool_name, 3)
        assert executed.origin == "SYSTEM"
        workbench_expected = {**expected, "limit": 3} if provider == "exa" else expected
        assert calls == [expected, workbench_expected]

        with runtime.storage["sessions"]() as db:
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


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_exa_search_uses_published_tool_config(monkeypatch, tmp_path, core, record_property):
    verify_published_search(monkeypatch, tmp_path, core, "exa", record_property)


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_linkup_search_uses_published_tool_config(monkeypatch, tmp_path, core, record_property):
    verify_published_search(monkeypatch, tmp_path, core, "linkup", record_property)
