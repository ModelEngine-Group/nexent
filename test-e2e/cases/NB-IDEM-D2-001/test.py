# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from uuid import uuid4

import pytest
from d3.assets import get_test_asset, model_id
from shared.asset_registry import mark_asset_state, register_asset
from shared.factories.conversation import delete_owned_conversation
from shared.http import MODEL_TIMEOUT, assert_status, client

CASE_ID = "NB-IDEM-D2-001"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D2"), pytest.mark.asyncio]


async def test_retry_completed_chat(tenant_a_user, northbound_key):
    key = uuid4().hex
    body = {"query": f"Reply with {key}", "agent_name": str(get_test_asset("agents", "basic_name")),
            "model_id": await model_id("llm", tenant_a_user)}
    owned = set()
    try:
        async with client("northbound", api_key=northbound_key, timeout=MODEL_TIMEOUT) as api:
            async def post(payload):
                response = await api.post("/nb/v1/chat/run", json=payload, headers={"Idempotency-Key": key})
                if "conversation_id" in response.headers and "conversation_created" in response.text:
                    cid = int(response.headers["conversation_id"])
                    owned.add(cid)
                    register_asset("owned_conversations", str(cid), cid, owner_case_id=CASE_ID, cleanup={
                        "service": "runtime", "identity": tenant_a_user.id, "method": "DELETE",
                        "path": f"/conversation/{cid}", "allowed_statuses": [200, 404],
                    })
                return response

            first = await post(body)
            assert_status(first, 200)
            assert "final_answer" in first.text and len(owned) == 1
            original = int(first.headers["conversation_id"])
            await asyncio.sleep(5)
            runs = set()
            for _ in range(2):
                retry = await post(body)
                assert_status(retry, 200)
                assert retry.headers["content-type"].startswith("application/json")
                assert retry.json()["conversation_id"] == original == int(retry.headers["conversation_id"])
                assert retry.json()["run_id"] == retry.headers["X-AgentOS-Run-ID"]
                runs.add(retry.json()["run_id"])
            assert len(runs) == 1
            conflict = await post({**body, "query": "different"})
            assert_status(conflict, 409)
            assert len(owned) == 1
            history = await api.get(f"/nb/v1/conversations/{original}")
            assert_status(history, 200)
            assert len([m for m in history.json()["data"]["history"] if m["role"] == "assistant"]) == 1
    finally:
        for cid in owned:
            await delete_owned_conversation(tenant_a_user, cid)
            mark_asset_state("owned_conversations", str(cid), "DELETED")
