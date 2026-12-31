# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from management.services.agent.nl2agent.resource_flow import _sources
from management.services.model import runtime_api
from tools.nl2agent.resources import semantic_retrieval


@pytest.fixture
def binding(mocker):
    scope = SimpleNamespace(user_id="actor", tenant_id="tenant-a")
    record = {
        "model_id": 7, "model_type": "embedding", "api_key": "provider-secret",
        "base_url": "https://private.invalid", "update_time": "2026-01-02T00:00:00+00:00",
        "embedding_dim": 2,
    }
    client = SimpleNamespace(invoke_model=AsyncMock())
    mocker.patch.object(runtime_api, "_model_client", return_value=client)
    mocker.patch.object(semantic_retrieval, "get_bound_model", return_value=record)
    factory = _sources().embedding_factory
    adapter, _, dimension = semantic_retrieval._resolve(scope.tenant_id, lambda row: factory(scope, row))
    assert dimension == 2
    return adapter, client.invoke_model


def test_batch_uses_actor_and_revision_without_provider_credentials(binding):
    adapter, invoke = binding
    vectors = [[1.0, 0.0], [0.0, 1.0]]
    invoke.return_value = SimpleNamespace(output=vectors)
    assert adapter.get_embeddings(["a", "b"], timeout=2, retries=0) == vectors
    invoke.assert_awaited_once()
    request, user_id, tenant_id = invoke.await_args.args
    assert (user_id, tenant_id) == ("actor", "tenant-a")
    assert request.model_id == 7
    assert request.expected_revision == "2026-01-02T00:00:00Z"
    assert request.input == ["a", "b"]
    assert "provider-secret" not in request.model_dump_json()
    assert "private.invalid" not in request.model_dump_json()


def test_failed_batch_is_not_replayed_locally(binding):
    adapter, invoke = binding
    invoke.side_effect = RuntimeError("MODEL_REVISION_MISMATCH")
    with pytest.raises(RuntimeError, match="MODEL_REVISION_MISMATCH"):
        adapter.get_embeddings(["a"], timeout=2, retries=0)
    invoke.assert_awaited_once()


def test_batch_obeys_remaining_preparation_timeout(binding):
    async def wait(*args):
        await asyncio.Event().wait()

    adapter, invoke = binding
    invoke.side_effect = wait
    with pytest.raises(TimeoutError):
        adapter.get_embeddings(["a"], timeout=0.01, retries=0)
    invoke.assert_awaited_once()
