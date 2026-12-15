# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Redis persistence, optimistic retries and scope boundaries for resource cards."""

import json
from dataclasses import replace
from unittest.mock import MagicMock

import pytest
from redis.exceptions import RedisError, WatchError

from contracts.nl2agent_resources import ResourceCardAction
from infrastructure.redis import nl2agent_state as service


@pytest.fixture
def scope():
    return service.ResourceScope("tenant", "user", 42, "7", "run")


@pytest.fixture
def redis(mocker):
    client = MagicMock()
    mocker.patch.object(service, "get_redis_client", return_value=client)
    client.pipeline.return_value.__enter__.return_value = client.pipeline.return_value
    return client


@pytest.mark.parametrize("operation", ["read", "update"])
@pytest.mark.parametrize("failure", ["missing", "connection", "json"])
def test_storage_failures_are_retryable(mocker, redis, scope, operation, failure):
    if failure == "missing":
        mocker.patch.object(service, "get_redis_client", return_value=None)
    elif failure == "connection":
        redis.get.side_effect = RedisError("unavailable")
        redis.pipeline.side_effect = RedisError("unavailable")
    else:
        redis.get.return_value = "broken json"
        redis.pipeline.return_value.get.return_value = "broken json"
    with pytest.raises(service.ResourceStateError) as error:
        if operation == "read":
            service._read(scope)
        else:
            service._update(scope, lambda state: {})
    assert error.value.code == "resource_state_unavailable"
    assert error.value.retryable is True


def test_watch_retry_budget_is_bounded(redis, scope):
    pipe = redis.pipeline.return_value
    pipe.get.return_value = None
    pipe.execute.side_effect = WatchError()
    with pytest.raises(service.ResourceStateError, match="resource_state_conflict") as error:
        service._update(scope, lambda state: {})
    assert error.value.retryable
    assert pipe.execute.call_count == 4


@pytest.mark.asyncio
async def test_async_operations_dispatch_to_control_lane(mocker, scope):
    from unittest.mock import AsyncMock

    dispatch = mocker.patch.object(service, "run_blocking", new=AsyncMock(return_value={"version": 1}))
    assert await service.read_resource_state(scope) == {"version": 1}
    dispatch.assert_awaited_once_with("nl2agent-read-resource-state", service._read, scope,
                                      lane="control-io", owner="infrastructure.redis.nl2agent_state")
    dispatch.reset_mock()
    change = lambda state: {}
    await service.update_resource_state(scope, change)
    dispatch.assert_awaited_once_with("nl2agent-resource-state", service._update, scope, change,
                                      lane="control-io", owner="infrastructure.redis.nl2agent_state")


@pytest.mark.parametrize("state,code", [
    (None, "resource_state_expired"),
    ({"conversation_id": "other"}, "resource_state_expired"),
    ({"conversation_id": "7", "run_id": "other"}, "resource_state_conflict"),
])
def test_require_current_run_rejects_stale_scope(scope, state, code):
    with pytest.raises(service.ResourceStateError, match=code):
        service.require_current_run(state, scope)


def test_issue_card_increments_version_without_mutating_previous(scope):
    state = {"conversation_id": "7", "run_id": "run", "version": 2, "card": None}
    assert service.require_current_run(state, scope) is state
    issued = service.issue_card(state, "requirement_resources")
    assert state["version"] == 2 and state["card"] is None
    assert issued["version"] == 3 and issued["card"]["subtype"] == "requirement_resources"
    action = ResourceCardAction(card_id=issued["card"]["id"], state_version=3)
    assert service.require_current_card(issued, scope, "requirement_resources", action) is issued
    with pytest.raises(service.ResourceStateError, match="resource_card_stale"):
        service.require_current_card(issued, scope, "installed_resource_binding", action)
    with pytest.raises(service.ResourceStateError, match="resource_state_expired"):
        service.require_current_card(None, scope, "requirement_resources", action)


def test_delayed_other_conversation_cannot_replace_current_card(redis, scope):
    values = {}
    pipe = redis.pipeline.return_value
    pipe.get.side_effect = values.get
    pipe.set.side_effect = lambda key, value, **kwargs: values.__setitem__(key, value)
    redis.get.side_effect = values.get
    other = replace(scope, conversation_id="8", run_id="other")

    def start(current):
        return {"conversation_id": scope.conversation_id, "run_id": scope.run_id,
                "version": 1, "card": {"id": "current", "subtype": "installed_resource_binding"}}

    service._update(scope, start)
    service._update(other, lambda current: {**start(current), "conversation_id": "8"})
    action = ResourceCardAction(card_id="current", state_version=1)
    assert service.require_current_card(service._read(scope), scope, "installed_resource_binding", action)
    assert service._read(other)["conversation_id"] == "8"
