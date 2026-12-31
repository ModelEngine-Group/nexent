# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Northbound reservations are scoped, expiring and released on failed staging."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException, Response

from agentos.identity import ServicePrincipal
from agentos.northbound.chat import NorthboundChatPreparation
from runtime.agentos.northbound import preparation as prep


ACTOR = ServicePrincipal("actor", "tenant")
pytestmark = pytest.mark.asyncio
IDEMPOTENCY_TTL_SECONDS = 600


def payload(**fields):
    return NorthboundChatPreparation(chat={"query": "hello", "agent_name": "demo", **fields})


@pytest.fixture
def state(mocker):
    snapshot = SimpleNamespace(
        get=lambda key: {"NORTHBOUND_IDEMPOTENCY_TTL_SECONDS": IDEMPOTENCY_TTL_SECONDS}[key]
    )
    mocker.patch.object(prep, "get_config_snapshot", lambda: snapshot)
    mocker.patch.object(prep, "_LOCAL_RESERVATIONS", {})
    mocker.patch.object(prep, "asyncio", sleep=AsyncMock())
    mocker.patch.object(prep, "check_and_consume_rate_limit")
    return mocker.patch.object(prep, "runtime_state_service", enabled=False)


async def test_local_expiry_duplicate_and_release(state, mocker):
    mocker.patch.object(prep, "monotonic", side_effect=[0, 1, IDEMPOTENCY_TTL_SECONDS + 1])
    await prep._reserve("key")
    with pytest.raises(prep.LimitExceededError, match="Duplicate"):
        await prep._reserve("key")
    await prep._reserve("key")
    await prep.release_northbound_reservation("key")
    assert not prep._LOCAL_RESERVATIONS


async def test_coordinator_outage_never_falls_back_to_process_lock(state):
    state.enabled = True
    state.acquire_idempotency_async = AsyncMock(side_effect=RuntimeError("offline"))
    with pytest.raises(prep.LimitExceededError, match="unavailable"):
        await prep._reserve("key")
    assert not prep._LOCAL_RESERVATIONS
    state.release_idempotency_async = AsyncMock(side_effect=RuntimeError("offline"))
    await prep.release_northbound_reservation("key")
    state.release_idempotency_async.assert_awaited_once_with("key")


async def test_keys_partition_actor_and_explicit_idempotency():
    request = payload()
    key = prep._reservation_key(request, ACTOR, 2)
    assert key != prep._reservation_key(request, ServicePrincipal("actor", "other"), 2)
    assert key != prep._reservation_key(payload(metadata={}), ACTOR, 2)
    request.idempotency_key = "one"
    assert prep._reservation_key(request, ACTOR, 2) == prep._reservation_key(request, ACTOR, 3)


@pytest.mark.parametrize("fields,status", [
    ({"conversation_id": 0}, 400), ({"conversation_id": 42}, 403), ({"replay_cursor": "replay"}, 422),
])
async def test_invalid_conversation_never_staged(state, mocker, fields, status):
    mocker.patch.object(prep, "run_blocking", return_value=False)
    stage = mocker.patch.object(prep, "stage_local_conversation")
    with pytest.raises(HTTPException) as caught:
        await prep.prepare_northbound_chat(payload(**fields), ACTOR)
    assert caught.value.status_code == status
    stage.assert_not_called()


async def test_size_and_rate_checks_precede_version_lookup(state, mocker):
    lookup = mocker.patch.object(prep, "run_blocking")
    mocker.patch.object(prep, "MAX_REQUEST_BYTES", 1)
    with pytest.raises(HTTPException) as caught:
        await prep.prepare_northbound_chat(payload(), ACTOR)
    assert caught.value.status_code == 413
    prep.MAX_REQUEST_BYTES = 65536
    prep.check_and_consume_rate_limit.side_effect = prep.LimitExceededError("busy")
    with pytest.raises(HTTPException) as caught:
        await prep.prepare_northbound_chat(payload(), ACTOR)
    assert caught.value.status_code == 429
    lookup.assert_not_called()


@pytest.mark.parametrize("accepted", [True, False])
async def test_only_successful_staging_transfers_reservation(state, mocker, accepted):
    mocker.patch.object(prep, "run_blocking", side_effect=[True, (2, 3), []])
    staged = object() if accepted else Response(status_code=409)
    stage = mocker.patch.object(prep, "stage_local_conversation", return_value=staged)
    mocker.patch.object(prep, "NorthboundPreparedChat", side_effect=SimpleNamespace)
    prep.asyncio.create_task.side_effect = asyncio.create_task
    request = payload(conversation_id=42, attachments=[], metadata={})
    result = await prep.prepare_northbound_chat(request, ACTOR)
    await asyncio.sleep(0)
    assert stage.await_args.kwargs["northbound"]
    assert not stage.await_args.args[1].enable_automation_tool
    if accepted:
        assert result.conversation is staged and result.reservation_key in prep._LOCAL_RESERVATIONS
    else:
        assert result is staged and not prep._LOCAL_RESERVATIONS
