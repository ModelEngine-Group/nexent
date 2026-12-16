# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import httpx
import pytest
from fastapi import FastAPI
from starlette.responses import StreamingResponse

from contracts.errors.exceptions import SnapshotCompilationError
from management.api.agent import conversation_run

RUN_ID = "a" * 32


@pytest.fixture
def app(mocker):
    mocker.patch.object(conversation_run, "get_current_user_id", return_value=("actor", "tenant"))
    application = FastAPI()
    application.include_router(conversation_run.router)
    from infrastructure.web.server.exception_handlers import register_exception_handlers

    register_exception_handlers(application)
    return application


def stream():
    async def chunks():
        yield "data: done\n\n"
    return StreamingResponse(chunks(), media_type="text/event-stream", headers={"X-AgentOS-Run-ID": RUN_ID})


@pytest.mark.asyncio
async def test_public_run_relays_signed_request_context_and_existing_sse(app, mocker):
    forward = mocker.patch.object(conversation_run, "forward_conversation_run", return_value=stream())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://management") as client:
        response = await client.post(
            "/agent/run?resume=true", json={"query": "question", "conversation_id": 42, "model_id": None},
            headers={"Cookie": "NEXT_LOCALE=en", "X-User-Timezone": "Asia/Shanghai"},
        )

    assert response.status_code == 200
    assert response.headers["X-AgentOS-Run-ID"] == RUN_ID
    assert response.text == "data: done\n\n"
    payload, user_id, tenant_id = forward.await_args.args
    assert (user_id, tenant_id) == ("actor", "tenant")
    assert payload.resume is True and payload.language == "en" and payload.timezone == "Asia/Shanghai"
    assert payload.request == {"query": "question", "conversation_id": 42, "model_id": None}


@pytest.mark.asyncio
async def test_public_resume_uses_cursor_operation_without_new_execution(app, mocker):
    run = mocker.patch.object(conversation_run, "forward_conversation_run")
    resume = mocker.patch.object(conversation_run, "forward_conversation_resume", return_value=stream())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://management") as client:
        response = await client.post(
            "/agent/run", json={"query": "", "conversation_id": 42},
            params={"resume": True, "run_id": RUN_ID, "after_event_id": f"{RUN_ID}:1"},
        )

    assert response.status_code == 200
    payload, user_id, tenant_id = resume.await_args.args
    assert (payload.conversation_id, payload.run_id, payload.after_event_id) == (42, RUN_ID, f"{RUN_ID}:1")
    assert (user_id, tenant_id) == ("actor", "tenant")
    run.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(("params", "body"), [
    ({"run_id": RUN_ID}, {"conversation_id": 42}),
    ({"resume": True, "after_event_id": f"{RUN_ID}:1"}, {"conversation_id": 42}),
    ({"resume": True, "run_id": RUN_ID}, {"conversation_id": 42, "is_debug": True}),
    ({"resume": True, "run_id": RUN_ID}, {"conversation_id": 0}),
])
async def test_public_resume_rejects_invalid_combinations(app, mocker, params, body):
    run = mocker.patch.object(conversation_run, "forward_conversation_run")
    resume = mocker.patch.object(conversation_run, "forward_conversation_resume")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://management") as client:
        response = await client.post("/agent/run", params=params, json={"query": "", **body})
    assert response.status_code == 422
    run.assert_not_called()
    resume.assert_not_called()


@pytest.mark.asyncio
async def test_public_run_forwards_idempotency_key_only_for_new_conversations(app, mocker):
    forward = mocker.patch.object(conversation_run, "forward_conversation_run", return_value=stream())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://management") as client:
        response = await client.post(
            "/agent/run", json={"query": "question"}, headers={"Idempotency-Key": "client-123"},
        )
        assert response.status_code == 200
        assert forward.await_args.args[0].idempotency_key == "client-123"

        for target, body, key in (
            ("/agent/run?resume=true", {"query": "", "conversation_id": 42}, "client-123"),
            ("/agent/run", {"query": "question", "is_debug": True}, "client-123"),
            ("/agent/run", {"query": "question"}, "invalid key"),
        ):
            response = await client.post(target, json=body, headers={"Idempotency-Key": key})
            assert response.status_code == 422

    forward.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(("path_id", "conversation_id"), [(RUN_ID, None), ("42", 42)])
async def test_public_stop_dispatches_one_exact_run(app, mocker, path_id, conversation_id):
    from contracts.agentos import AgentRunState, AgentStop

    active = mocker.patch.object(conversation_run, "forward_active_run", return_value=RUN_ID)
    stop = mocker.patch.object(conversation_run, "forward_scoped_stop", return_value=AgentRunState(
        run_id=RUN_ID, conversation_id=42, status="running", latest_event_id=None, cancellation_requested=True,
    ))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://management") as client:
        response = await client.get(f"/agent/stop/{path_id}")
    assert response.status_code == 200
    assert response.json()["run_id"] == RUN_ID and response.json()["cancellation_requested"]
    assert active.await_count == int(conversation_id is not None)
    stop.assert_awaited_once_with(AgentStop(run_id=RUN_ID, conversation_id=conversation_id), "actor", "tenant")


@pytest.mark.asyncio
async def test_public_numeric_stop_without_active_run_never_broadcasts(app, mocker):
    mocker.patch.object(conversation_run, "forward_active_run", return_value=None)
    stop = mocker.patch.object(conversation_run, "forward_scoped_stop")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://management") as client:
        response = await client.get("/agent/stop/42")
    assert response.status_code == 200 and response.json()["already_stopped"]
    stop.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", [
    ValueError("Ambiguous MCP endpoint: duplicate registration"),
    LookupError("MCP server is not available"),
])
async def test_public_run_translates_configuration_snapshot_failures_to_conflict(app, mocker, cause):
    # Regression: snapshot compilation failures of the configuration classes
    # (contract/unresolved) leaked as an opaque 500; they now surface as an
    # actionable 409 carrying the AGENTSPACE_AGENT_SNAPSHOT_CONFLICT code.
    mocker.patch.object(
        conversation_run, "forward_conversation_run",
        side_effect=SnapshotCompilationError("resource", cause),
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://management") as client:
        response = await client.post("/agent/run", json={"query": "question"})

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "030106"
    assert body["details"] == {
        "stage": "resource",
        "category": "contract" if isinstance(cause, ValueError) else "unresolved",
        "cause": type(cause).__name__,
    }


@pytest.mark.asyncio
async def test_public_run_keeps_compiler_snapshot_failures_on_the_500_path(app, mocker):
    # Infrastructure-class compilation failures stay internal (500); only the
    # configuration classes are translated into a client-actionable 409.
    mocker.patch.object(
        conversation_run, "forward_conversation_run",
        side_effect=SnapshotCompilationError("resource", TypeError("boom")),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://management") as client:
        response = await client.post("/agent/run", json={"query": "question"})

    assert response.status_code == 500
