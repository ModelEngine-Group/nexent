# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from uuid import uuid4

import pytest

from d3.assets import get_test_asset
from shared.factories.memory import _create_agent_memory, cleanup_owned_memory
from shared.http import MODEL_TIMEOUT, assert_status, client


@pytest.mark.case_id("MEM-RECORD-D3-001")
@pytest.mark.stage("D3")
@pytest.mark.asyncio
async def test_record_search_respects_lifecycle(tenant_a_admin):
    marker = f"Memory lifecycle {uuid4().hex}"
    memory_id = await _create_agent_memory(tenant_a_admin, marker, require_indexed=True)
    new_memory_id = None
    path = f"/memory/records/{memory_id}"
    query = {
        "query": marker,
        "agent_id": str(get_test_asset("agents", "basic_id")),
        "layers": ["agent"],
        "top_k": 20,
        "threshold": 0.0,
        "hybrid": True,
    }

    try:
        async with client("config", token=tenant_a_admin.access_token, timeout=MODEL_TIMEOUT) as api:
            async def matching_records(record_id):
                result = await api.post("/memory/records/search", json=query)
                assert_status(result, 200)
                return [row for row in result.json()["items"] if row["memory_id"] == record_id]

            results = await matching_records(memory_id)
            assert len(results) == 1 and results[0]["metadata"]["status"] == "active"

            assert_status(await api.patch(path, json={"status": "disabled"}), 200)
            record = await api.get(path)
            assert_status(record, 200)
            assert record.json()["status"] == "disabled"
            assert await matching_records(memory_id) == []

            assert_status(await api.patch(path, json={"status": "active"}), 200)
            results = await matching_records(memory_id)
            assert len(results) == 1 and results[0]["metadata"]["status"] == "active"

            assert_status(await api.delete(path), 200)
            assert_status(await api.get(path), 404)
            assert await matching_records(memory_id) == []

            new_memory_id = await _create_agent_memory(tenant_a_admin, marker, require_indexed=True)
            assert new_memory_id != memory_id
            assert await matching_records(new_memory_id)
            assert await matching_records(memory_id) == []
    finally:
        try:
            if new_memory_id is not None:
                await cleanup_owned_memory(tenant_a_admin, new_memory_id)
        finally:
            await cleanup_owned_memory(tenant_a_admin, memory_id)
