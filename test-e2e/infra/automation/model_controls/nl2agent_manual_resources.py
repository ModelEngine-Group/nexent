# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise an uncovered requirement against persisted Skill and MCP resources."""

from tools.nl2agent.resources import flow as nl2agent_resource_flow
import io
import os
from contextlib import ExitStack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zipfile import ZipFile

import httpx
import pytest
from fastapi import FastAPI
from fastmcp import FastMCP
from redis import Redis
from sqlalchemy import create_engine, inspect

from contracts.nl2agent.resources import RequirementDiscoveryInput, ResourceCardAction, VerificationCheck
from tools.nl2agent.resources import semantic_retrieval as semantic
from infrastructure.redis import nl2agent_retrieval_progress as progress, nl2agent_state as state_service
from infrastructure.system_configuration import runtime as configuration
from management.api.agent.creator import routes as creator
from management.api.mcp import remote_mcp
from management.api.skill import skill as skill_api
from management.api.tool import configuration as tool_config
from management.services.agent.nl2agent import drafts as nl2agent
from permission.resources import denylist as resource_denylist
from management.services.skill import service as skills
from management.services.skill import shared_tool
from management.services.tool import configuration as tools, discovery as tool_discovery
from model_controls.database import database_fixture
from model_controls.runtime import serve_fixture
from nexent.skills.skill_manager import SkillManager
from management.services.agent.nl2agent import resource_flow as flow
from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError
from shared.factories.redis_target import deployed_redis_urls
from shared.postgres import postgres_url


DESCRIPTION = "Convert a document to canonical plain text."


async def save_skill(client, name, kind):
    content = "Convert the document to canonical plain text."
    manifest = f"---\nname: {name}\ndescription: {DESCRIPTION}\n---\n{content}\n"
    if kind == "create":
        response = await client.post("/api/skills", json={
            "name": name, "description": DESCRIPTION, "content": content, "source": "custom",
        })
    else:
        upload = ("SKILL.md", manifest.encode(), "text/markdown")
        if kind == "zip":
            data = io.BytesIO()
            with ZipFile(data, "w") as archive:
                archive.writestr(f"{name}/SKILL.md", manifest)
            upload = (f"{name}.zip", data.getvalue(), "application/zip")
        response = await client.post(
            "/api/skills/upload", files={"file": upload}, data={"skill_name": name, "source": "custom"},
        )
    assert response.status_code == 201, response.text
    return response.json()["skill_id"]


async def save_mcp(client, name, scope, monkeypatch, resources):
    server = FastMCP("manual-resource-fixture")

    @server.tool(description=DESCRIPTION)
    def canonicalize_document(text: str) -> str:
        return " ".join(text.split())

    monkeypatch.setattr(tools, "_refresh_openapi_services_in_mcp", lambda tenant_id: None)
    monkeypatch.setattr(tools, "get_local_tools", lambda: [])
    monkeypatch.setattr(tools, "get_langchain_tools", lambda: [])
    # The tenant's internal MCP is unrelated to this user-owned remote service.
    monkeypatch.setattr(tool_discovery, "get_tenant_local_mcp_server", lambda _: "")
    fetch_tools = tool_discovery.get_tool_from_remote_mcp_server

    async def scan_remote(**kwargs):
        if kwargs["mcp_server_name"] == "outer-apis":
            return []
        return await fetch_tools(**kwargs)

    monkeypatch.setattr(tool_discovery, "get_tool_from_remote_mcp_server", scan_remote)
    url = resources.enter_context(serve_fixture(server.http_app(transport="sse", path="/sse"), lifespan="on"))
    response = await client.post("/api/mcp/add", json={
        "name": name, "server_url": f"{url}/sse", "enabled": True, "description": DESCRIPTION,
    })
    assert response.status_code == 200, response.text
    await tools.update_tool_list(tenant_id=scope.tenant_id, user_id=scope.user_id)
    return response.json()["mcp_id"]


def card_action(card, **fields):
    return ResourceCardAction(card_id=card["card_id"], state_version=card["state_version"], **fields)


async def assert_resume(scope, client, kind, monkeypatch, resources):
    name = "document-canonicalizer"
    query = "Normalize the supplied document to plain text"
    identity = {"tenant_id": scope.tenant_id, "user_id": scope.user_id}

    initial = await flow.discover(scope, [RequirementDiscoveryInput(
        query=query, search_queries={"zh": "规格化文稿", "en": "normalize supplied document"},
    )], "generate")
    [unmatched] = initial["requirements"]
    assert unmatched["installed_candidates"] == unmatched["installable_candidates"] == []
    await flow.verify(scope, initial["verification_batch_id"], [VerificationCheck(
        requirement_id=unmatched["requirement_id"], accepted=[], assessments=[],
    )])
    gap = await flow.show_card(scope)
    [row] = gap["requirements"]
    requirement_id = row["requirement_id"]
    assert row["coverage_status"] == "uncovered"
    with pytest.raises(ResourceStateError, match="required_resource_not_bound"):
        await flow.apply_card_action(scope, gap["subtype"], "continue", card_action(gap, selected_resource_refs=[]))

    if kind == "mcp":
        resource_type = "mcp_server"
        resource_id = await save_mcp(client, name, scope, monkeypatch, resources)
        catalog = await nl2agent._load_installed_resource_catalog(**identity)
        [resource] = [item for item in catalog if item.get("mcp_service_name") == name]
    else:
        resource_type = "skill"
        resource_id = await save_skill(client, name, kind)
        catalog = await nl2agent._load_installed_resource_catalog(**identity)
        [resource] = [item for item in catalog if item["candidate_ref"] == f"skill:{resource_id}"]
    reference = resource["candidate_ref"]
    assert resource["description"] == DESCRIPTION
    assert type(resource_id) is int and resource_id > 0

    stored = await state_service.read_resource_state(scope)
    assert nl2agent_resource_flow.coverage_rows(stored)[0]["coverage_status"] == "uncovered"
    with pytest.raises(ResourceStateError, match="invalid_resource_action"):
        await flow.apply_card_action(scope, gap["subtype"], "refresh_user_confirmed_coverage", card_action(gap))
    with monkeypatch.context() as checks:
        discover = AsyncMock(side_effect=AssertionError("User-confirmed resources must not trigger retrieval"))
        verify = AsyncMock(side_effect=AssertionError("User-confirmed resources must not require capability verification"))
        checks.setattr(flow, "discover", discover)
        checks.setattr(flow, "verify", verify)
        recheck = AsyncMock(side_effect=AssertionError("Coverage refresh must not recheck repository candidates"))
        checks.setattr(flow, "_repository_tools_to_recheck", recheck)
        link = await client.post("/api/agent/nl2agent/resource_links", json={
            "agent_id": scope.agent_id, "conversation_id": int(scope.conversation_id),
            "card_id": gap["card_id"], "state_version": gap["state_version"],
            "requirement_id": requirement_id, "resource_type": resource_type, "resource_id": resource_id,
            "user_confirmed": True,
        })
        assert link.status_code == 200, link.text
        result = await flow.apply_card_action(
            scope, gap["subtype"], "refresh_user_confirmed_coverage", card_action(gap),
        )
        discover.assert_not_awaited()
        verify.assert_not_awaited()
        recheck.assert_not_awaited()

    covered = result["card"]
    _, bound = await nl2agent._load_verified_nl2agent_state(agent_id=scope.agent_id, **identity)
    assert bound == []
    [row] = covered["requirements"]
    assert row["requirement_id"] == requirement_id and row["coverage_status"] == "covered"
    [selected] = row["covered_resources"]
    assert selected["candidate_ref"] == reference and selected["user_confirmed"] is True
    assert "retrieval_score" not in selected
    assert [item["candidate"]["candidate_ref"] for item in covered["resources"]] == [reference]

    selection = card_action(covered, selected_resource_refs=[reference])
    with pytest.raises(ResourceStateError, match="binding_not_ready"):
        await flow.apply_card_action(scope, covered["subtype"], "continue", selection)

    group, item_id = reference.split(":")
    binding_path = "/api/tool/update" if group == "tool" else "/api/skills/instance/update"
    options = {"params": {}} if group == "tool" else {"config_values": {}}
    binding = await client.post(binding_path, json={
        "agent_id": scope.agent_id, f"{group}_id": int(item_id), "enabled": True, **options,
    })
    assert binding.status_code == 200, binding.text
    handoff = await flow.apply_card_action(scope, covered["subtype"], "continue", selection)
    assert handoff == {
        "purpose": "generate", "action": "continue",
        "confirmed_requirements": [{"query": query, "required": True, "bound": True}],
    }


async def run_manual_resource_case(kind, monkeypatch):
    config = configuration.SystemConfigurationRuntime(loader=AsyncMock(return_value={}))
    config.store_snapshot(configuration.DEFAULT_CATALOG.defaults)
    monkeypatch.setattr(configuration, "_process_runtime", config)
    monkeypatch.setattr(semantic, "resolve_model", AsyncMock(return_value=None))
    monkeypatch.setattr(nl2agent, "_load_internal_uninstalled_resource_catalog", AsyncMock(return_value=[]))
    redis_url = os.environ.get("NEXENT_TEST_NL2AGENT_REDIS_URL") or deployed_redis_urls()[0]
    with Redis.from_url(redis_url, decode_responses=True) as redis, TemporaryDirectory(prefix="nl2a-skills-") as root:
        assert redis.ping()
        monkeypatch.setattr(state_service, "get_redis_client", lambda: redis)
        monkeypatch.setattr(progress, "get_redis_client", lambda: redis)
        monkeypatch.setattr(SkillManager, "_instance", None)
        manager = SkillManager(root)
        monkeypatch.setattr(skills, "get_skill_manager", lambda: manager)
        db = None
        engine = create_engine(postgres_url(), hide_parameters=True)
        try:
            with database_fixture(monkeypatch, SimpleNamespace(url="http://fixture.invalid"), base_engine=engine) as db:
                monkeypatch.setattr(resource_denylist.configuration_database, "session", db["sessions"])
                monkeypatch.setattr(shared_tool, "get_db_session", db["sessions"])
                scope = ResourceScope(db["tenant"], db["owner"], db["agent_id"], "1", "manual-resource-fixture")
                for router in (skill_api, tool_config):
                    monkeypatch.setattr(router, "get_current_user_id", lambda *_: (scope.user_id, scope.tenant_id))
                for router in (remote_mcp, creator):
                    monkeypatch.setattr(
                        router, "get_current_user_info", lambda *_: (scope.user_id, scope.tenant_id, "en"),
                    )
                app = FastAPI()
                app.dependency_overrides[creator.require_agent_create_permission] = lambda: None
                for module in (creator, skill_api, tool_config, remote_mcp):
                    app.include_router(module.router, prefix="/api")
                try:
                    with ExitStack() as resources:
                        async with httpx.AsyncClient(
                            transport=httpx.ASGITransport(app=app), base_url="http://fixture.invalid",
                        ) as client:
                            await assert_resume(scope, client, kind, monkeypatch, resources)
                finally:
                    redis.delete(scope.key)
                    progress.clear_progress(scope)
                    assert not redis.exists(scope.key, progress._key(scope), progress._key(scope) + ":sequence")
        finally:
            try:
                if db is not None:
                    assert not inspect(engine).has_schema(db["schema"])
            finally:
                engine.dispose()
