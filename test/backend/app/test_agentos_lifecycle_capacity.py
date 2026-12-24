# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from agentos.protocol import AgentOperation
from contracts.constants import environment
from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from runtime.agentos.lifecycle import commands as resume
from runtime.agentos.middleware import AgentOSMiddleware

ACTOR = ServicePrincipal("actor", "tenant")
RUN_ID = "a" * 32


@pytest.mark.asyncio
@pytest.mark.parametrize(("operation", "has_record", "task"), [
    (AgentOperation.INSPECT, True, "agentos-read-execution"),
    (AgentOperation.INSPECT, False, "agentos-run-ownership"),
    (AgentOperation.RESUME, False, "agentos-run-ownership"),
    (AgentOperation.ACKNOWLEDGE_PROJECTION, False, "agentos-run-ownership"),
])
@pytest.mark.parametrize(("failure", "code", "message", "retry_after"), [
    (ThreadCapacityExceeded("control-io", 48, 32), "THREAD_POOL_CAPACITY_FULL", "The thread pool is at capacity.", "1"),
    (ThreadQueueTimedOut("control-io", 2.5), "THREAD_POOL_QUEUE_TIMEOUT", "Thread pool queue wait timed out.", "3"),
])
async def test_signed_lifecycle_propagates_thread_pool_failure(
    mocker, operation, has_record, task, failure, code, message, retry_after,
):
    async def execute(name, function, *args, lane, owner, **kwargs):
        assert (lane, owner) == ("control-io", "runtime")
        if name == task:
            raise failure
        return function(*args, **kwargs)

    mocker.patch.object(environment, "JWT_SECRET", "test-lifecycle-capacity")
    mocker.patch.object(resume, "runtime_state_service", SimpleNamespace(enabled=True))
    mocker.patch.object(resume, "conversation_belongs_to", return_value=True)
    record = {"conversation_id": 42, "status": "completed", "cancellation_requested": False} if has_record else None
    mocker.patch.object(resume, "read_execution", return_value=record)
    journal = mocker.patch.object(resume, "AsyncRunJournal", autospec=True).return_value
    blocking = mocker.patch.object(resume, "run_blocking", side_effect=execute)
    app = FastAPI()
    app.add_middleware(AgentOSMiddleware)
    app.include_router(resume.create_run_lifecycle_router())
    body = json.dumps({"run_id": RUN_ID, "conversation_id": 42}).encode()
    token = sign_call(operation, body, ACTOR)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://runtime") as client:
        response = await client.post(operation.value, content=body, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 429
    assert response.headers["retry-after"] == retry_after
    assert response.headers["x-agentos-run-id"] == RUN_ID
    assert response.json() == {"code": code, "message": message, "retryable": True}
    assert blocking.await_args.args[0] == task
    journal.run_state.assert_not_called()
    journal.replay.assert_not_called()
    journal.wait.assert_not_awaited()
    journal.acknowledge_projection.assert_not_called()
