# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise Planning preparation through the real shared Agent factory."""
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
import sys
from unittest.mock import AsyncMock, patch

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "automation"))
import prepare_d4_shared_assets as preparation


@pytest.mark.asyncio
@pytest.mark.parametrize("group,saved_id,saved_steps,expected_steps,rejected", [
    ("planning_chat", 41, 20, 20, False),
    ("chat", 41, 5, 5, False),
    ("planning_chat", 41, 5, 20, True),
    ("planning_chat", 99, 20, 20, True),
])
async def test_owned_published_chat_capacity(group, saved_id, saved_steps, expected_steps, rejected):
    calls = []

    def response(data):
        return httpx.Response(200, json=data, request=httpx.Request("POST", "http://example.test"))

    class API:
        async def post(self, path, json):
            calls.append((path, json))
            if path == "/agent/update":
                return response({"agent_id": 41})
            if path == "/agent/search_info":
                return response({"data": {"agent_id": saved_id, "max_steps": saved_steps, "author": "Test Suite"}})
            assert path == "/agent/41/publish"
            return response({"version_no": 1})

        async def put(self, path):
            assert path == "/agent/clear_new/41"
            return response({})

    @asynccontextmanager
    async def api(*args, **kwargs):
        yield API()

    with patch.object(preparation, "client", api), patch.object(preparation, "register_asset") as registered, \
         patch.object(preparation, "model_id", AsyncMock(return_value=115)), \
         patch.object(preparation, "load_model_catalog", AsyncMock(return_value=([{"model_id": 115, "display_name": "Configured LLM"}], None, None))):
        action = getattr(preparation, "prepare_" + group)
        if rejected:
            with pytest.raises(AssertionError, match="execution budget"):
                await action(SimpleNamespace(id="tenant_a_admin", access_token="fixture-only"))
        else:
            result = await action(SimpleNamespace(id="tenant_a_admin", access_token="fixture-only"))
            assert result["NEXENT_TEST_CHAT_AGENT"]
        created = next(body for path, body in calls if path == "/agent/update")
        assert created["max_steps"] == expected_steps
        assert created["model_ids"] == [115]
        assert not any(path.startswith("/model/") for path, _ in calls)
        owned = [call for call in registered.call_args_list if call.args[:2] == ("d4_owned_agents", "41")]
        assert len(owned) == 1
        assert owned[0].kwargs["cleanup"]["json"] == {"agent_id": 41}
        assert owned[0].kwargs["cleanup"]["method"] == "DELETE"
