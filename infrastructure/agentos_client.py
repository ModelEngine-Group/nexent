# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Neutral HTTP transport and typed clients for signed AgentOS operations."""

import asyncio
import logging

import httpx
from pydantic import ValidationError
from starlette.background import BackgroundTask
from starlette.responses import Response, StreamingResponse

from contracts.agentos import (
    MAX_REQUEST_BYTES,
    RECOVERY_STATUS_ACTOR,
    ManagementOperation,
    AgentActiveRun,
    AgentMemoryReceipt,
    AgentMemoryStore,
    AgentMessageRunLookup,
    AgentOSOperation,
    AgentOperation,
    AgentRunLookup,
    AgentRunReference,
    AgentStop,
    BackgroundRun,
    DebugRunReference,
    AgentLegacyResume, AgentResume,
    AgentRunState,
    CompatibilityConversationRun,
    CompatibilityStop,
    CreatorRunStop,
    CreatorRunStopResult,
    CursorlessConversationResume,
    DebugConversationIngress,
    EvaluationAgentResult,
    MemoryOperation,
    ModelInvocation,
    ModelMetadata,
    ModelOperation,
    ModelReference,
    ModelResult,
    PreparedAgentCreatorRun,
    PreparedAgentRun,
    PreparedConversationIngress,
    PreparedEphemeralRun,
    PreparedEvaluationRun,
    PreparedSkillCreatorRun,
    TrackedBackgroundResult,
    RunSpecModel,
    RuntimeRecoveryStatus,
    WorkbenchDebugSkillLookup,
)
from contracts.northbound_chat import NorthboundChatAudit, NorthboundChatPreparation, NorthboundPreparedChat
from contracts.northbound_a2a import NorthboundA2APrepare, NorthboundA2APrepared, NorthboundA2AResult, NorthboundA2ATask
from contracts.evaluation import AgentEvaluationTrialRunRequest
from contracts.evaluation_trial import EvaluationTrialPreparation, EvaluationTrialScore, PreparedEvaluationTrial
from contracts.creator_ingress import CreatorIngressRequest, CreatorPromptAction, CreatorPromptActionResult
from contracts.automation_ingress import (
    AutomationCancellationResult,
    AutomationManualAdmission,
    AutomationManualCompletion,
    AutomationManualPreparation,
    AutomationRunCancellation,
)
from contracts.errors.exceptions import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from contracts.constants import environment
from infrastructure.agentos_identity import AgentOSIdentityError, ServicePrincipal, sign_call
from nexent.monitor import get_monitoring_manager

_STREAM_TIMEOUT = httpx.Timeout(connect=10.0, read=None, write=30.0, pool=10.0)
_REQUEST_TIMEOUT = httpx.Timeout(connect=10.0, read=30.0, write=30.0, pool=10.0)
_MODEL_TIMEOUT = httpx.Timeout(connect=10.0, read=180.0, write=30.0, pool=10.0)
logger = logging.getLogger(__name__)
_error_logger = logging.getLogger("interface_errors.agentos")
_HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade",
}


def _response_headers(headers):
    excluded = _HOP_HEADERS | {name.strip().lower() for name in headers.get("connection", "").split(",")}
    return {name: value for name, value in headers.items() if name.lower() not in excluded}


def log_agentos_response(
    operation: AgentOSOperation, response: httpx.Response, *,
    body: bytes | None = None, read_error: Exception | None = None,
) -> None:
    """Record failed HTTP responses at the call site before any error translation."""
    if _error_logger.handlers and not response.is_success:
        _error_logger.error(
            "AgentOS request failed operation=%s status=%d\n%s",
            operation.value, response.status_code,
            (response.content if body is None else body).decode(
                response.encoding or "utf-8", errors="backslashreplace",
            ),
            exc_info=read_error,
            stack_info=True,
        )


class AgentOSClient:
    def __init__(self, runtime_url, create_client):
        self.runtime_url = runtime_url.rstrip("/")
        self.create_client = create_client

    def _request(self, operation, payload, user_id, tenant_id):
        body = payload.model_dump_json().encode("utf-8")
        if len(body) > MAX_REQUEST_BYTES:
            raise RuntimeUpstreamError(
                status_code=413,
                content=b'{"code":"AGENTOS_REQUEST_TOO_LARGE"}',
                headers={"content-type": "application/json"},
            )
        try:
            token = sign_call(operation, body, ServicePrincipal(user_id, tenant_id))
        except AgentOSIdentityError as exc:
            raise RuntimeServiceUnavailableError("Internal runtime authentication is not configured") from exc
        headers = get_monitoring_manager().get_trace_headers()
        headers.update({"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        return f"{self.runtime_url}/api{operation.value}", body, headers

    async def stop_creator_run(
        self, payload: CreatorRunStop, user_id: str, tenant_id: str,
    ) -> CreatorRunStopResult:
        result = await self._post_json(ManagementOperation.CREATOR_RUN_STOP, payload, user_id, tenant_id)
        return self._validate_result(CreatorRunStopResult, result)

    async def prepare_conversation_ingress(
        self, payload: CompatibilityConversationRun, user_id: str, tenant_id: str,
    ) -> PreparedConversationIngress | Response:
        response = await self._post_response(
            ManagementOperation.PREPARE_CONVERSATION, payload, user_id, tenant_id, _MODEL_TIMEOUT,
        )
        if response.status_code == 202:
            return Response(content=response.content, status_code=202, headers=_response_headers(response.headers))
        return self._validate_result(PreparedConversationIngress, self._json_object(response))

    async def confirm_conversation_ingress(
        self, payload: AgentRunReference, user_id: str, tenant_id: str,
    ) -> AgentRunReference:
        result = await self._post_json(ManagementOperation.CONFIRM_CONVERSATION, payload, user_id, tenant_id)
        return self._validate_result(AgentRunReference, result)

    async def project_conversation_ingress(
        self, payload: AgentRunReference, user_id: str, tenant_id: str,
    ) -> None:
        await self._post_json(ManagementOperation.PROJECT_CONVERSATION, payload, user_id, tenant_id, _MODEL_TIMEOUT)

    async def resolve_cursorless_conversation(
        self, payload: AgentLegacyResume, user_id: str, tenant_id: str,
    ) -> CursorlessConversationResume:
        result = await self._post_json(ManagementOperation.RESOLVE_CURSORLESS_CONVERSATION, payload, user_id, tenant_id)
        return self._validate_result(CursorlessConversationResume, result)

    async def reject_conversation_ingress(
        self, payload: AgentRunReference, user_id: str, tenant_id: str,
    ) -> None:
        await self._post_json(ManagementOperation.REJECT_CONVERSATION, payload, user_id, tenant_id)

    async def prepare_debug_conversation(
        self, payload: CompatibilityConversationRun, user_id: str, tenant_id: str,
    ) -> DebugConversationIngress:
        result = await self._post_json(ManagementOperation.PREPARE_DEBUG_CONVERSATION, payload, user_id, tenant_id, _MODEL_TIMEOUT)
        return self._validate_result(DebugConversationIngress, result)

    async def release_debug_conversation(
        self, payload: WorkbenchDebugSkillLookup, user_id: str, tenant_id: str,
    ) -> None:
        await self._post_json(ManagementOperation.RELEASE_DEBUG_CONVERSATION, payload, user_id, tenant_id)

    async def prepare_northbound_chat(
        self, payload: NorthboundChatPreparation, user_id: str, tenant_id: str,
    ) -> NorthboundPreparedChat | Response:
        response = await self._post_response(
            ManagementOperation.PREPARE_NORTHBOUND_CHAT, payload, user_id, tenant_id, _MODEL_TIMEOUT,
        )
        if response.status_code == 202:
            return Response(content=response.content, status_code=202, headers=_response_headers(response.headers))
        return self._validate_result(NorthboundPreparedChat, self._json_object(response))

    async def authorize_northbound_replay(self, user_id: str, tenant_id: str) -> None:
        await self._post_json(ManagementOperation.NORTHBOUND_CHAT_RATE, RunSpecModel(), user_id, tenant_id)

    async def record_northbound_chat(
        self, payload: NorthboundChatAudit, user_id: str, tenant_id: str,
    ) -> None:
        await self._post_json(ManagementOperation.NORTHBOUND_CHAT_AUDIT, payload, user_id, tenant_id)

    async def lookup_northbound_stop(
        self, payload: CompatibilityStop, user_id: str, tenant_id: str,
    ) -> AgentActiveRun:
        result = await self._post_json(ManagementOperation.LOOKUP_NORTHBOUND_STOP, payload, user_id, tenant_id)
        return self._validate_result(AgentActiveRun, result)

    async def reconcile_northbound_stop(
        self, payload: AgentRunReference, user_id: str, tenant_id: str,
    ) -> AgentActiveRun:
        result = await self._post_json(ManagementOperation.RECONCILE_NORTHBOUND_STOP, payload, user_id, tenant_id)
        return self._validate_result(AgentActiveRun, result)

    async def prepare_northbound_a2a(
        self, payload: NorthboundA2APrepare, user_id: str, tenant_id: str,
    ) -> NorthboundA2APrepared:
        result = await self._post_json(ManagementOperation.PREPARE_NORTHBOUND_A2A, payload, user_id, tenant_id, _MODEL_TIMEOUT)
        return self._validate_result(NorthboundA2APrepared, result)

    async def get_northbound_a2a_task(self, payload: NorthboundA2ATask, user_id: str, tenant_id: str) -> dict:
        return await self._post_json(ManagementOperation.GET_NORTHBOUND_A2A_TASK, payload, user_id, tenant_id)

    async def project_northbound_a2a(self, payload: NorthboundA2AResult, user_id: str, tenant_id: str) -> None:
        await self._post_json(ManagementOperation.PROJECT_NORTHBOUND_A2A, payload, user_id, tenant_id)

    async def prepare_evaluation_trial(
        self, payload: AgentEvaluationTrialRunRequest, user_id: str, tenant_id: str, *, snapshot_only: bool = False,
    ) -> PreparedEvaluationTrial:
        request = EvaluationTrialPreparation(**payload.model_dump(), snapshot_only=True) if snapshot_only else payload
        result = await self._post_json(ManagementOperation.PREPARE_EVALUATION_TRIAL, request, user_id, tenant_id, _MODEL_TIMEOUT)
        return self._validate_result(PreparedEvaluationTrial, result)

    async def score_evaluation_trial(self, payload: EvaluationTrialScore, user_id: str, tenant_id: str) -> dict:
        return await self._post_json(ManagementOperation.SCORE_EVALUATION_TRIAL, payload, user_id, tenant_id, _MODEL_TIMEOUT)

    async def cancel_automation_run(
        self, payload: AutomationRunCancellation, user_id: str, tenant_id: str,
    ) -> AutomationCancellationResult:
        result = await self._post_json(ManagementOperation.CANCEL_AUTOMATION_RUN, payload, user_id, tenant_id)
        return self._validate_result(AutomationCancellationResult, result)

    async def prepare_automation_run(
        self, payload: AutomationManualPreparation, user_id: str, tenant_id: str,
    ) -> AutomationManualAdmission:
        result = await self._post_json(ManagementOperation.PREPARE_AUTOMATION_RUN, payload, user_id, tenant_id, _STREAM_TIMEOUT)
        return self._validate_result(AutomationManualAdmission, result)

    async def complete_automation_run(
        self, payload: AutomationManualCompletion, user_id: str, tenant_id: str,
    ) -> dict:
        return await self._post_json(ManagementOperation.COMPLETE_AUTOMATION_RUN, payload, user_id, tenant_id, _STREAM_TIMEOUT)

    async def start_prepared_run(self, payload: PreparedAgentRun, user_id: str, tenant_id: str) -> AgentRunReference:
        result = await self._post_json(AgentOperation.RUN, payload, user_id, tenant_id)
        return self._validate_result(AgentRunReference, result)

    async def store_agent_memory(
        self, payload: AgentMemoryStore, user_id: str, tenant_id: str,
    ) -> AgentMemoryReceipt:
        result = await self._post_json(MemoryOperation.STORE, payload, user_id, tenant_id, timeout=_MODEL_TIMEOUT)
        return self._validate_result(AgentMemoryReceipt, result)

    async def run_ephemeral(
        self, payload: PreparedEphemeralRun | PreparedSkillCreatorRun | PreparedAgentCreatorRun, user_id: str, tenant_id: str,
    ) -> StreamingResponse:
        return await self._open_stream(AgentOperation.RUN_EPHEMERAL, payload, user_id, tenant_id)

    async def apply_creator_prompt(
        self, payload: CreatorPromptAction, user_id: str, tenant_id: str,
    ) -> CreatorPromptActionResult:
        result = await self._post_json(AgentOperation.APPLY_CREATOR_PROMPT, payload, user_id, tenant_id)
        try:
            return CreatorPromptActionResult.model_validate(result)
        except ValidationError as exc:
            raise RuntimeServiceUnavailableError("Invalid Creator prompt action response") from exc

    async def project_creator_run(self, payload: CreatorIngressRequest, user_id: str, tenant_id: str) -> StreamingResponse:
        return await self._open_stream(ManagementOperation.PREPARE_CREATOR_RUN, payload, user_id, tenant_id)

    async def resume(self, request: AgentResume, user_id: str, tenant_id: str) -> StreamingResponse:
        return await self._open_stream(AgentOperation.RESUME, request, user_id, tenant_id)

    async def acknowledge_projection(self, request: AgentRunReference, user_id: str, tenant_id: str) -> None:
        await self._post_json(AgentOperation.ACKNOWLEDGE_PROJECTION, request, user_id, tenant_id)

    async def resume_legacy(self, request: AgentLegacyResume, user_id: str, tenant_id: str) -> StreamingResponse:
        return await self._open_stream(AgentOperation.RESUME_LEGACY, request, user_id, tenant_id)

    async def _open_stream(self, operation, request, user_id, tenant_id):
        url, body, headers = self._request(operation, request, user_id, tenant_id)
        client = self.create_client(headers=headers, timeout=_STREAM_TIMEOUT, follow_redirects=False)
        try:
            async with asyncio.timeout(environment.AGENTOS_STREAM_OPEN_TIMEOUT_SECONDS):
                upstream = await client.send(client.build_request("POST", url, content=body), stream=True)
        except BaseException as exc:
            await client.aclose()
            if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
                logger.warning(
                    "agentos_stream_open_timeout operation=%s phase=headers threshold_seconds=%s error_type=%s",
                    operation.name, environment.AGENTOS_STREAM_OPEN_TIMEOUT_SECONDS, type(exc).__name__,
                )
                raise RuntimeServiceTimeoutError("Runtime agent run request timed out") from exc
            if isinstance(exc, httpx.RequestError):
                raise RuntimeServiceUnavailableError("Runtime service is unavailable") from exc
            raise

        closed = False

        async def close_upstream():
            nonlocal closed
            if not closed:
                closed = True
                try:
                    await upstream.aclose()
                finally:
                    await client.aclose()

        rejected_chunks = None
        read_error = None
        if not upstream.is_success and _error_logger.handlers:
            # Some callers close a rejected stream without reading it. Read its
            # error body here, keeping the original wire bytes for the caller.
            rejected_chunks = []
            try:
                async with asyncio.timeout(_REQUEST_TIMEOUT.read):
                    if upstream.is_stream_consumed:
                        rejected_chunks.append(upstream.content)
                    else:
                        async for chunk in upstream.aiter_raw():
                            rejected_chunks.append(chunk)
            except (TimeoutError, httpx.HTTPError) as exc:
                read_error = exc
            finally:
                await close_upstream()
            error_body = b"".join(rejected_chunks)
            if read_error is None and "content-encoding" in upstream.headers:
                try:
                    error_body = httpx.Response(
                        upstream.status_code, headers=upstream.headers, content=error_body,
                    ).content
                except httpx.DecodingError:
                    pass  # Preserve the bytes actually returned by the peer.
            log_agentos_response(operation, upstream, body=error_body, read_error=read_error)

        async def body_iterator():
            try:
                if rejected_chunks is None:
                    async for chunk in upstream.aiter_raw():
                        yield chunk
                else:
                    for chunk in rejected_chunks:
                        yield chunk
                    if read_error is not None:
                        raise read_error
            finally:
                await close_upstream()

        return StreamingResponse(
            body_iterator(), status_code=upstream.status_code, headers=_response_headers(upstream.headers),
            background=BackgroundTask(close_upstream),
        )

    async def run_prepared_evaluation(self, payload: PreparedEvaluationRun, user_id: str, tenant_id: str) -> EvaluationAgentResult:
        result = await self._post_json(
            AgentOperation.EVALUATION_CASE, payload, user_id, tenant_id, _STREAM_TIMEOUT,
        )
        return self._validate_result(EvaluationAgentResult, result)

    async def recovery_status(self) -> RuntimeRecoveryStatus:
        result = await self._post_json(
            AgentOperation.RECOVERY_STATUS, RunSpecModel(), RECOVERY_STATUS_ACTOR, RECOVERY_STATUS_ACTOR,
        )
        try:
            return RuntimeRecoveryStatus.model_validate(result, strict=False)
        except ValidationError as exc:
            raise RuntimeServiceUnavailableError("Invalid AgentOS recovery status") from exc

    async def find_active_run(self, conversation_id: int, user_id: str, tenant_id: str) -> str | None:
        result = await self._post_json(
            AgentOperation.ACTIVE, CompatibilityStop(conversation_id=conversation_id), user_id, tenant_id,
        )
        return self._validate_result(AgentActiveRun, result).run_id

    async def stop_debug_run(self, run_id: str, user_id: str, tenant_id: str) -> dict:
        return await self._post_json(
            AgentOperation.STOP, DebugRunReference(run_id=run_id), user_id, tenant_id,
        )

    async def inspect_run(
        self, payload: AgentRunLookup | AgentMessageRunLookup, user_id: str, tenant_id: str,
    ) -> AgentRunState:
        result = await self._post_json(AgentOperation.INSPECT, payload, user_id, tenant_id)
        return self._validate_result(AgentRunState, result)

    async def stop_run(self, payload: AgentStop, user_id: str, tenant_id: str) -> AgentRunState:
        result = await self._post_json(AgentOperation.STOP, payload, user_id, tenant_id)
        return self._validate_result(AgentRunState, result)

    async def get_model(self, model_id: int, user_id: str, tenant_id: str) -> ModelMetadata:
        payload = ModelReference(model_id=model_id)
        result = await self._post_json(ModelOperation.GET, payload, user_id, tenant_id)
        return self._validate_result(ModelMetadata, result)

    async def invoke_model(self, payload: ModelInvocation, user_id: str, tenant_id: str) -> ModelResult:
        result = await self._post_json(ModelOperation.INVOKE, payload, user_id, tenant_id, _MODEL_TIMEOUT)
        return self._validate_result(ModelResult, result)

    async def model_command(self, operation, payload, user_id, tenant_id):
        response = await self._post_json(operation, payload, user_id, tenant_id, _MODEL_TIMEOUT)
        if "result" not in response:
            raise RuntimeServiceUnavailableError("Invalid AgentOS model administration response")
        return response["result"]

    @staticmethod
    def _validate_result(schema, result):
        try:
            return schema.model_validate(result)
        except ValidationError as exc:
            raise RuntimeServiceUnavailableError("Invalid AgentOS response") from exc

    async def _post_json(self, operation, payload, user_id, tenant_id, timeout=_REQUEST_TIMEOUT):
        response = await self._post_response(operation, payload, user_id, tenant_id, timeout)
        return self._json_object(response)

    async def _post_response(self, operation, payload, user_id, tenant_id, timeout):
        url, body, headers = self._request(operation, payload, user_id, tenant_id)
        try:
            async with self.create_client(headers=headers, timeout=timeout, follow_redirects=False) as client:
                response = await client.post(url, content=body)
        except httpx.TimeoutException as exc:
            raise RuntimeServiceTimeoutError("AgentOS request timed out") from exc
        except httpx.RequestError as exc:
            raise RuntimeServiceUnavailableError("Runtime service is unavailable") from exc
        if not response.is_success:
            log_agentos_response(operation, response)
            raise RuntimeUpstreamError(
                status_code=response.status_code, content=response.content, headers=_response_headers(response.headers),
            )
        return response

    @staticmethod
    def _json_object(response):
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeServiceUnavailableError("AgentOS response is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise RuntimeServiceUnavailableError("AgentOS response is not a JSON object")
        return payload
