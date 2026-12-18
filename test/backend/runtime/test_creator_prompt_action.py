# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Keep Prompt confirmation on the signed Management-to-Runtime boundary."""

import httpx
import pytest
from agentos.protocol import AgentOperation
from contracts.constants import environment
from agentos.ingress.creator import CreatorPromptAction
from contracts.errors.exceptions import RuntimeCoordinationUnavailableError
from agentos.errors import RuntimeServiceTimeoutError, RuntimeUpstreamError
from fastapi import FastAPI
from management.services.agent.runtime import client as runtime_client
from runtime.agentos.middleware import AgentOSMiddleware
from runtime.api.agent import creator as creator_ingress
from management.services.agent.nl2agent import prompt_service as nl2agent_prompt_service

from web.agentos_client import AgentOSClient
from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError

ACTOR = ServicePrincipal("owner", "tenant")
SCOPE = ResourceScope("tenant", "owner", 7, "42", "a" * 32)
DATA = {"card_id": "card", "prompt_revision": "revision", "prompt": "User-approved text"}


@pytest.mark.asyncio
async def test_signed_client_applies_prompt_in_runtime_and_preserves_conflict(mocker):
    mocker.patch.object(environment, "JWT_SECRET", "creator-prompt-action-test")
    app = FastAPI(root_path="/api")
    app.include_router(creator_ingress.router)
    app.add_middleware(AgentOSMiddleware)
    apply = mocker.patch.object(creator_ingress, "apply_creator_prompt_action", return_value={
        "card": {"card_id": "card", "status": "applied"}, "saved": True, "resume": True,
    })
    client = AgentOSClient(
        "http://runtime",
        lambda **options: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), **options),
    )
    mocker.patch.object(runtime_client, "_agentos_client", return_value=client)
    fallback = mocker.patch.object(nl2agent_prompt_service, "apply_action")
    result = await runtime_client.apply_creator_prompt_in_runtime(SCOPE, "apply", DATA, resume_confirmation=True)
    assert result == {"card": {"card_id": "card", "status": "applied"}, "saved": True, "resume": True}
    apply.assert_awaited_once_with(SCOPE, "apply", DATA, resume_confirmation=True)

    payload = CreatorPromptAction(run_id=SCOPE.run_id, conversation_id=42, agent_id=7, action="apply", data=DATA)
    body = payload.model_dump_json().encode()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://runtime") as raw:
        assert (await raw.post(AgentOperation.APPLY_CREATOR_PROMPT.value, content=body)).status_code == 401
        wrong_token = sign_call(AgentOperation.RUN, body, ACTOR)
        response = await raw.post(
            AgentOperation.APPLY_CREATOR_PROMPT.value, content=body, headers={"Authorization": "Bearer " + wrong_token},
        )
        assert response.status_code == 401
    assert apply.await_count == 1

    apply.side_effect = ResourceStateError("prompt_card_stale")
    with pytest.raises(ResourceStateError, match="prompt_card_stale"):
        await runtime_client.apply_creator_prompt_in_runtime(SCOPE, "apply", DATA)
    fallback.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [
    RuntimeUpstreamError(404, b'{"code":"AGENTOS_OPERATION_NOT_FOUND"}', {}),
    RuntimeServiceTimeoutError("timed out"),
])
async def test_only_old_runtime_unsupported_operation_uses_compatibility_path(mocker, failure):
    client = mocker.Mock()
    client.apply_creator_prompt = mocker.patch.object(
        AgentOSClient, "apply_creator_prompt", side_effect=failure,
    )
    mocker.patch.object(runtime_client, "_agentos_client", return_value=client)
    fallback = mocker.patch.object(nl2agent_prompt_service, "apply_action", return_value={"old": True})
    if isinstance(failure, RuntimeUpstreamError):
        assert await runtime_client.apply_creator_prompt_in_runtime(SCOPE, "apply", DATA) == {"old": True}
        fallback.assert_awaited_once_with(SCOPE, "apply", DATA, resume_confirmation=False)
    else:
        with pytest.raises(RuntimeCoordinationUnavailableError):
            await runtime_client.apply_creator_prompt_in_runtime(SCOPE, "apply", DATA)
        fallback.assert_not_awaited()
