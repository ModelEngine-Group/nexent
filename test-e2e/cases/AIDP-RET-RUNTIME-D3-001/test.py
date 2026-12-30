# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Historical/live runtime retrieval: inert legacy policy and managed overrides."""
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

CASE_ID = "AIDP-RET-RUNTIME-D3-001"
INSTANCE_CONFIG = {
    "search_method": "vector_search|full_text_search|graph_search",
    "top_k": 20,
    "reranking_enable": False,
    "multi_modal": False,
}


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D3")
@pytest.mark.asyncio
async def test_runtime_legacy_policy_is_inert_and_managed_override_is_run_scoped(tenant_a_admin):
    admin = tenant_a_admin
    llm_id = await model_id("llm", admin)
    tool_id = await managed_search_tool_id(admin)
    agents: list[int] = []
    kds_id = ""

    async def create_agent(label: str, config: dict) -> tuple[int, str]:
        async with client("config", token=admin.access_token) as api:
            created = await api.post("/agent/update", json={
                "name": f"d3_rt_{uuid.uuid4().hex[:8]}",
                "display_name": f"D3 Runtime {label} {uuid.uuid4().hex[:6]}",
                "description": "Runtime retrieval policy fixture",
                "author": "Nexent Test Suite",
                "business_description": "Owned by the runtime retrieval contract",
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
                "prompt": "Search the selected knowledge base and answer from it.",
            })
        assert_status(created, 200)
        agent_id = int(created.json()["agent_id"])
        agents.append(agent_id)
        async with client("config", token=admin.access_token) as api:
            info = await api.post("/agent/search_info", json={"agent_id": agent_id, "version_no": 0})
            assert_status(info, 200)
            name = str(info.json()["name"])
            updated = await api.post("/tool/update", json={
                "tool_id": tool_id, "agent_id": agent_id, "version_no": 0,
                "enabled": True, "params": {"kds_list": [kds_id], **config},
            })
            assert_status(updated, 200)
            published = await api.post(
                f"/agent/{agent_id}/publish",
                json={"version_name": f"runtime-{uuid.uuid4().hex[:6]}", "release_note": "runtime retrieval fixture"},
            )
            assert_status(published, 200)
        return agent_id, name

    async def read_params(agent_id: int) -> dict:
        async with client("config", token=admin.access_token) as api:
            response = await api.post("/tool/search", json={"agent_id": agent_id, "tool_id": tool_id})
        assert_status(response, 200)
        return response.json()["params"]

    async def clear_wire() -> None:
        async with httpx.AsyncClient(timeout=15, trust_env=False) as mock:
            assert_status(await mock.post(runner_url("/_wire-log/clear")), 200)

    async def wire_calls() -> list[dict]:
        async with httpx.AsyncClient(timeout=15, trust_env=False) as mock:
            response = await mock.get(runner_url("/_wire-log"), params={"limit": 200})
        assert_status(response, 200)
        return [json.loads(record["request_body"]) for record in response.json().get("records") or []
                if "FusionSearch" in str(record.get("path"))]

    async def runtime_run(agent_id: int, payload: dict) -> None:
        async with client("runtime", token=admin.access_token, timeout=300) as api:
            async with api.stream("POST", "/agent/run", json={
                "agent_id": agent_id, "history": [], "is_debug": True,
                "query": "AIDP Search provides what capability? Answer from the knowledge base.",
                **payload,
            }) as response:
                assert_status(response, 200)
                events = await read_sse(response, limit=4000)
        assert events, "the runtime run produced no events"

    async def northbound_run(api_key: str, agent_name: str, tool_params: dict | None,
                             expected: int | tuple[int, ...] = 200) -> list[dict]:
        async with client("northbound", api_key=api_key, timeout=300) as api:
            async with api.stream("POST", "/nb/v1/chat/run", json={
                "agent_name": agent_name,
                "query": "AIDP Search provides what capability? Answer from the knowledge base.",
                **({"tool_params": tool_params} if tool_params is not None else {}),
            }) as response:
                assert_status(response, expected)
                if expected == 200:
                    events = await read_sse(response, limit=4000)
                    assert events, "the northbound run produced no events"
                    return events
                await response.aread()
        return []

    try:
        async with client("config", token=admin.access_token) as api:
            created_kb = await api.post(
                "/aidp-mgmt/knowledge-bases",
                json=await create_payload(admin, f"d3-runtime-{uuid.uuid4().hex[:10]}", ingroup_permission="PRIVATE"),
            )
        assert_status(created_kb, 200)
        kds_id = str(created_kb.json()["kds_id"])

        first_agent, first_name = await create_agent("First", INSTANCE_CONFIG)
        second_agent, _ = await create_agent(
            "Second", {**INSTANCE_CONFIG, "top_k": 7, "reranking_enable": True,
                       "reranking_mode": "high_accuracy"},
        )

        # A stored legacy conversation policy cannot replace instance values.
        await clear_wire()
        await runtime_run(first_agent, {
            "retrieval_config": {"top_k": 3, "reranking_enable": True},
            "knowledge_scope": {"kds_ids": [kds_id]},
        })
        legacy_calls = await wire_calls()
        assert legacy_calls, "the legacy-policy run did not reach AIDP"
        assert all(call.get("topk") == 20 and call.get("reranking_enable") is False
                   for call in legacy_calls), legacy_calls

        # A managed northbound override applies to that run only.
        async with client("config", token=admin.access_token) as api:
            token = await api.post("/user/tokens")
        assert_status(token, 200)
        token_body = token.json().get("data") or token.json()
        access_key = token_body.get("access_key")
        token_id = token_body.get("token_id") or token_body.get("id")
        try:
            await clear_wire()
            await northbound_run(access_key, first_name, {
                "agents": {first_name: {"tools": {"aidp_search": {"top_k": 11}}}},
            })
            override_calls = await wire_calls()
            assert override_calls, "the northbound override run did not reach AIDP"
            assert all(call.get("topk") == 11 for call in override_calls), override_calls

            # An invalid raw override fails before provider HTTP. The public
            # endpoint accepts the streaming request and reports the rejection
            # inside the stream, so the provider wire is the proof of failure.
            await clear_wire()
            invalid_events = await northbound_run(access_key, first_name, {
                "agents": {first_name: {"tools": {"aidp_search": {"top_k": 0}}}},
            })
            assert await wire_calls() == [], "an invalid override must fail before provider HTTP"
            invalid_text = json.dumps(invalid_events, ensure_ascii=False).lower()
            assert "error" in invalid_text or "invalid" in invalid_text or "top_k" in invalid_text, invalid_events
        finally:
            async with client("config", token=admin.access_token) as api:
                revoked = await api.delete(f"/user/tokens/{token_id}")
                assert_status(revoked, (200, 404))

        # No configuration write happened, and the independent instance is intact.
        assert (await read_params(first_agent))["top_k"] == 20
        assert (await read_params(first_agent))["reranking_enable"] is False
        assert (await read_params(second_agent))["top_k"] == 7
        assert (await read_params(second_agent))["reranking_enable"] is True
    finally:
        async with client("config", token=admin.access_token) as api:
            for agent_id in reversed(agents):
                cleanup = await api.request("DELETE", "/agent", json={"agent_id": agent_id})
                assert cleanup.status_code in (200, 404)
        if kds_id:
            async with client("config", token=admin.access_token) as api:
                cleanup = await api.delete(f"/aidp-mgmt/knowledge-bases/{quote(kds_id, safe='')}")
                assert cleanup.status_code in (200, 404)
