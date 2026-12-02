# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from starlette.responses import JSONResponse, StreamingResponse

from contracts.agentos import (
    AgentLegacyResume,
    AgentResume,
    AgentRunReference,
    CompatibilityConversationRun,
    CursorlessConversationResume,
    DebugConversationIngress,
    PreparedAgentRun,
    PreparedConversationIngress,
    PreparedEphemeralRun,
    WorkbenchDebugSkillLookup,
)
from contracts.errors.exceptions import RuntimeServiceUnavailableError
from infrastructure.agentos_identity import ServicePrincipal
from runtime.agentos import conversation_ingress

ACTOR = ServicePrincipal("owner", "tenant")
REFERENCE = AgentRunReference(conversation_id=42, run_id="a" * 32)
PAYLOAD = CompatibilityConversationRun(request={"query": "hello", "agent_id": 7}, idempotency_key="once")
SNAPSHOT = PreparedAgentRun.model_validate({
    **REFERENCE.model_dump(), "mode": "nexent", "input": {"query": "hello"}, "language": "en",
    "resource": {"agent_id": 7, "version_no": 2, "name": "agent", "description": "test",
                 "prompt_templates": {"system_prompt": "Answer"}},
    "models": {"llm": {"model_id": 11, "alias": "demo", "revision": "revision"}},
    "workbench_config_version": 3, "runtime_metadata": {}, "runtime_metadata_version": 2,
})


@pytest.fixture
def services(monkeypatch):
    manager = SimpleNamespace(
        prepare_conversation_ingress=AsyncMock(return_value=PreparedConversationIngress(
            snapshot=SNAPSHOT, created=True, workbench_version=3,
            opening_events=[{"type": "workbench_config_resolved", "content": {"config_version": 3}}],
        )),
        confirm_conversation_ingress=AsyncMock(return_value=REFERENCE),
        project_conversation_ingress=AsyncMock(),
    )

    async def frames():
        yield f'id: {REFERENCE.run_id}:1\nevent: agentos_observer\ndata: {{"type":"text","content":"answer"}}\n\n'
        yield f'id: {REFERENCE.run_id}:2\nevent: agentos_terminal\ndata: {{"status":"completed"}}\n\n'

    admission = AsyncMock(return_value=REFERENCE)
    resume = AsyncMock(return_value=StreamingResponse(frames(), headers={"X-AgentOS-Run-ID": REFERENCE.run_id}))
    monkeypatch.setattr(conversation_ingress, "AgentOSClient", lambda *args: manager)
    monkeypatch.setattr(conversation_ingress, "start_prepared_run", admission)
    monkeypatch.setattr(conversation_ingress, "resume_run", resume)
    return manager, admission, resume


@pytest.mark.asyncio
async def test_runtime_admits_locally_and_streams_with_existing_public_format(services):
    manager, admission, resume = services

    response = await conversation_ingress.open_conversation(PAYLOAD, ACTOR)

    manager.prepare_conversation_ingress.assert_awaited_once_with(PAYLOAD, ACTOR.user_id, ACTOR.tenant_id)
    admission.assert_awaited_once_with(SNAPSHOT, ACTOR)
    manager.confirm_conversation_ingress.assert_awaited_once_with(REFERENCE, ACTOR.user_id, ACTOR.tenant_id)
    resume.assert_awaited_once_with(AgentResume(**REFERENCE.model_dump()), ACTOR)
    manager.project_conversation_ingress.assert_not_awaited()
    assert response.headers["conversation_id"] == "42"
    assert response.headers["run_id"] == REFERENCE.run_id
    assert response.headers["X-Workbench-Config-Version"] == "3"
    assert response.headers["X-Runtime-Metadata-Version"] == "2"
    content = b"".join([chunk async for chunk in response.body_iterator]).decode()
    assert '"type": "conversation_created"' in content
    assert '"type": "workbench_config_resolved"' in content
    assert '{"type":"text","content":"answer"}' in content
    assert "agentos_observer" not in content
    assert "event: agentos_terminal" in content
    manager.project_conversation_ingress.assert_awaited_once_with(REFERENCE, ACTOR.user_id, ACTOR.tenant_id)


@pytest.mark.asyncio
async def test_duplicate_response_returns_without_admitting_or_subscribing(services):
    manager, admission, resume = services
    duplicate = JSONResponse({"status": "pending"}, status_code=202, headers={"Retry-After": "1"})
    manager.prepare_conversation_ingress.return_value = duplicate

    assert await conversation_ingress.open_conversation(PAYLOAD, ACTOR) is duplicate

    admission.assert_not_awaited()
    resume.assert_not_awaited()
    manager.confirm_conversation_ingress.assert_not_awaited()


@pytest.mark.asyncio
async def test_wrong_confirmed_reference_does_not_open_another_stream(services):
    manager, admission, resume = services
    manager.confirm_conversation_ingress.return_value = REFERENCE.model_copy(update={"run_id": "b" * 32})

    with pytest.raises(RuntimeServiceUnavailableError, match="different conversation run"):
        await conversation_ingress.open_conversation(PAYLOAD, ACTOR)

    admission.assert_awaited_once()
    resume.assert_not_awaited()
    manager.project_conversation_ingress.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejection_releases_staged_turn_without_subscribing(services):
    manager, admission, resume = services
    manager.reject_conversation_ingress = AsyncMock()
    admission.side_effect = HTTPException(409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"})

    with pytest.raises(HTTPException) as caught:
        await conversation_ingress.open_conversation(PAYLOAD, ACTOR)

    assert caught.value.headers["X-Stream-Status"] == "conflict"
    assert caught.value.headers["X-AgentOS-Run-ID"] == REFERENCE.run_id
    manager.reject_conversation_ingress.assert_awaited_once_with(REFERENCE, ACTOR.user_id, ACTOR.tenant_id)
    manager.confirm_conversation_ingress.assert_not_awaited()
    resume.assert_not_awaited()


@pytest.mark.parametrize(("kind", "status"), [("empty", None), ("settled", "completed"), ("pending", "streaming")])
@pytest.mark.asyncio
async def test_cursorless_terminal_and_pending_states_do_not_open_a_stream(services, kind, status):
    import json

    manager, admission, resume = services
    manager.resolve_cursorless_conversation = AsyncMock(return_value=CursorlessConversationResume(
        kind=kind, status=status if kind == "settled" else None,
    ))
    payload = AgentLegacyResume(conversation_id=42)

    response = await conversation_ingress.resume_cursorless_conversation(payload, ACTOR)

    assert json.loads(response.body)["status"] == status
    manager.resolve_cursorless_conversation.assert_awaited_once_with(payload, ACTOR.user_id, ACTOR.tenant_id)
    admission.assert_not_awaited()
    resume.assert_not_awaited()


@pytest.mark.parametrize(("status", "image_grant", "release"), [
    (200, False, True),
    (200, True, False),
    (429, True, True),
])
@pytest.mark.asyncio
async def test_debug_is_local_and_releases_mount_grants_after_admission(services, monkeypatch, status, image_grant, release):
    manager, admission, _ = services
    snapshot = PreparedEphemeralRun(
        mode="nexent", run_id=REFERENCE.run_id, resource=SNAPSHOT.resource,
        models=SNAPSHOT.models, input=SNAPSHOT.input, language="en", debug=True,
    )
    grant = WorkbenchDebugSkillLookup(run_id=snapshot.run_id, agent_id=7, agent_version=2)
    manager.prepare_debug_conversation = AsyncMock(return_value=DebugConversationIngress(
        snapshot=snapshot, opening_events=[], grant=grant, preserve_image_grant=image_grant,
    ))
    manager.release_debug_conversation = AsyncMock()

    async def frames():
        yield b'data: {"type":"text","content":"answer"}\n\n'

    upstream = StreamingResponse(frames(), status_code=status) if status == 200 else JSONResponse({}, status_code=status)
    run = AsyncMock(return_value=upstream)
    monkeypatch.setattr(conversation_ingress, "open_ephemeral_run", run)
    request = object()

    public = await conversation_ingress.open_debug_conversation(PAYLOAD, ACTOR, request, 42)

    assert public.status_code == status
    assert public.headers.get("conversation_id") == ("42" if status == 200 else None)
    run.assert_awaited_once_with(request, snapshot, ACTOR)
    admission.assert_not_awaited()
    if release:
        manager.release_debug_conversation.assert_awaited_once_with(grant, ACTOR.user_id, ACTOR.tenant_id)
    else:
        manager.release_debug_conversation.assert_not_awaited()
