# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""AIDP retrieval configuration: persistence, rejection, isolation and run scopes."""
from __future__ import annotations

import json
import uuid
from urllib.parse import quote

import httpx
import pytest

from d3.assets import model_id
from shared.aidp import create_payload, managed_search_tool_id
from shared.ext_knowledge import runner_url
from shared.http import assert_status, client
from shared.sse import read_sse

CASE_ID = "AIDP-RET-CONFIG-API-D2-001"
AIDP_AGENT_CONFIG = {
    "search_method": "vector_search|full_text_search|graph_search",
    "top_k": 20,
    "reranking_enable": False,
    "multi_modal": False,
    "score_threshold": 0,
    "vector_score_threshold": 0,
    "full_text_score_threshold": 0,
    "graph_score_threshold": 0,
}


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D2")
@pytest.mark.asyncio
async def test_aidp_retrieval_config_persistence_isolation_and_run_scope(tenant_a_admin):
    admin = tenant_a_admin
    llm_id = await model_id("llm", admin)
    tool_id = await managed_search_tool_id(admin)
    kb_name = f"d2-retrieval-config-{uuid.uuid4().hex[:10]}"
    owned_agents: list[int] = []
    kds_id = ""
    wire_records: list[dict] = []

    async def create_agent(label: str) -> tuple[int, str]:
        async with client("config", token=admin.access_token) as api:
            created = await api.post("/agent/update", json={
                "name": f"d2_cfg_{uuid.uuid4().hex[:8]}",
                "display_name": f"D2 Retrieval {label} {uuid.uuid4().hex[:6]}",
                "description": "AIDP retrieval configuration fixture",
                "author": "Nexent Test Suite",
                "business_description": "Owned by the retrieval configuration contract",
                "max_steps": 5,
                "provide_run_summary": False,
                "model_ids": [llm_id],
                "enabled_tool_ids": [tool_id],
                "enabled_skill_ids": [],
                "enabled": True,
                "version_no": 0,
                "allow_chat_metadata": False,
                "is_a2a": False,
                "related_agent_ids": [],
                "prompt": "Search the selected AIDP knowledge base and answer from it.",
            })
        assert_status(created, 200)
        agent_id = int(created.json()["agent_id"])
        owned_agents.append(agent_id)
        async with client("config", token=admin.access_token) as api:
            info = await api.post("/agent/search_info", json={"agent_id": agent_id, "version_no": 0})
        assert_status(info, 200)
        return agent_id, str(info.json()["name"])

    async def save_params(agent_id: int, params: dict):
        async with client("config", token=admin.access_token) as api:
            response = await api.post("/tool/update", json={
                "tool_id": tool_id, "agent_id": agent_id, "version_no": 0,
                "enabled": True, "params": params,
            })
        return response

    async def read_params(agent_id: int) -> dict:
        async with client("config", token=admin.access_token) as api:
            response = await api.post("/tool/search", json={"agent_id": agent_id, "tool_id": tool_id})
        assert_status(response, 200)
        return response.json()["params"]

    async def clear_wire() -> None:
        async with httpx.AsyncClient(timeout=15, trust_env=False) as mock:
            assert_status(await mock.post(runner_url("/_wire-log/clear")), 200)

    async def load_wire() -> list[dict]:
        async with httpx.AsyncClient(timeout=15, trust_env=False) as mock:
            response = await mock.get(runner_url("/_wire-log"), params={"limit": 200})
        assert_status(response, 200)
        return [record for record in response.json().get("records") or []
                if "FusionSearch" in str(record.get("path"))]

    async def run_agent(agent_id: int, payload: dict) -> None:
        async with client("runtime", token=admin.access_token, timeout=300) as api:
            async with api.stream("POST", "/agent/run", json={
                "agent_id": agent_id, "history": [], "is_debug": True,
                "query": "AIDP Search provides what capability? Answer from the knowledge base.",
                **payload,
            }) as response:
                assert_status(response, 200)
                events = await read_sse(response, limit=4000)
        assert events, "agent run produced no events"

    try:
        async with client("config", token=admin.access_token) as api:
            created_kb = await api.post(
                "/aidp-mgmt/knowledge-bases",
                json=await create_payload(admin, kb_name, ingroup_permission="PRIVATE"),
            )
        assert_status(created_kb, 200)
        kds_id = str(created_kb.json()["kds_id"])

        first_agent, first_name = await create_agent("First")
        second_agent, second_name = await create_agent("Second")

        params = {**AIDP_AGENT_CONFIG, "kds_list": [kds_id]}
        assert_status(await save_params(first_agent, params), 200)
        saved = await read_params(first_agent)
        assert saved["top_k"] == 20
        assert saved["reranking_enable"] is False
        assert saved["multi_modal"] is False
        assert saved["score_threshold"] == 0
        assert saved["vector_score_threshold"] == 0
        assert saved["full_text_score_threshold"] == 0
        assert saved["graph_score_threshold"] == 0
        assert saved["kds_list"] == [kds_id]

        # Invalid values are rejected before persistence and before any provider call.
        await clear_wire()
        for invalid in (
            {"top_k": 0},
            {"top_k": 101},
            {"search_method": "not-a-method"},
            {"reranking_enable": "yes"},
            {"hybrid_top_k": 60, "top_k": 10},
        ):
            rejected = await save_params(first_agent, invalid)
            assert rejected.status_code in (400, 422), (invalid, rejected.status_code, rejected.text)
        assert await load_wire() == [], "invalid configuration must be rejected before provider HTTP"
        unchanged = await read_params(first_agent)
        assert unchanged["top_k"] == 20 and unchanged["reranking_enable"] is False

        # Independent instances keep their own fixed values.
        second_params = {**params, "top_k": 7, "reranking_enable": True,
                         "reranking_mode": "high_accuracy"}
        assert_status(await save_params(second_agent, second_params), 200)
        assert (await read_params(second_agent))["top_k"] == 7
        assert (await read_params(first_agent))["top_k"] == 20

        # A run-scoped override reaches the provider request for that run only.
        await clear_wire()
        await run_agent(first_agent, {
            "tool_params": {"agents": {first_name: {"tools": {"aidp_search": {"top_k": 9}}}}},
        })
        override_calls = await load_wire()
        assert override_calls, "the overridden run did not reach AIDP"
        assert all(json.loads(record["request_body"]).get("topk") == 9 for record in override_calls)
        assert (await read_params(first_agent))["top_k"] == 20, "a run override must not persist"

        # A legacy conversation retrieval_config is inert: the instance value wins.
        await clear_wire()
        await run_agent(first_agent, {
            "retrieval_config": {"top_k": 3, "reranking_enable": True},
            "knowledge_scope": {"kds_ids": [kds_id]},
        })
        legacy_calls = await load_wire()
        assert legacy_calls, "the legacy-config run did not reach AIDP"
        assert all(json.loads(record["request_body"]).get("topk") == 20 for record in legacy_calls)
        assert all(json.loads(record["request_body"]).get("reranking_enable") is False for record in legacy_calls)
        assert (await read_params(first_agent))["top_k"] == 20

        # The independent instance still reports its own configuration.
        assert (await read_params(second_agent))["top_k"] == 7
        assert (await read_params(second_agent))["reranking_enable"] is True
    finally:
        async with client("config", token=admin.access_token) as api:
            for agent_id in reversed(owned_agents):
                cleanup = await api.request("DELETE", "/agent", json={"agent_id": agent_id})
                assert cleanup.status_code in (200, 404)
        if kds_id:
            async with client("config", token=admin.access_token) as api:
                cleanup = await api.delete(
                    f"/aidp-mgmt/knowledge-bases/{quote(kds_id, safe='')}"
                )
                assert cleanup.status_code in (200, 404)
