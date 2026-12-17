# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
External A2A Agent Proxy Tool.

This tool allows Nexent agents to call external A2A agents as sub-agents.
It provides a unified interface for invoking remote A2A endpoints.
"""

import asyncio
import json
import logging
import uuid
from contextlib import aclosing
from copy import deepcopy
from dataclasses import dataclass
from threading import Event, Lock
from typing import Any, AsyncIterator, Callable, Dict, List, Optional
from urllib.parse import urlparse

import httpx

from nexent.core.agent_names import allocate_external_agent_names
from nexent.core.agents.output.answer import normalize_public_answer
from nexent.core.agents.resources.a2a_preview import A2AAnswerPreview
from nexent.core.agents.sandbox.execution_policy import check_remote_isolation
from nexent.core.concurrency import ManagedTaskSpec, RunCancellationScope, get_current_thread_manager
from nexent.core.utils.observer import ProcessType


# Protocol type constants (must match backend/management/db/a2a/repository.py definitions)
PROTOCOL_JSONRPC = "JSONRPC"
PROTOCOL_HTTP_JSON = "HTTP+JSON"
PROTOCOL_GRPC = "GRPC"

logger = logging.getLogger("a2a_agent_proxy")


def _is_timeout_error(exc: BaseException) -> bool:
    return isinstance(exc, (TimeoutError, httpx.TimeoutException)) or (
        "timeout" in type(exc).__name__.lower()
    )


def _log_timeout_once(
    exc: BaseException,
    *,
    event: str,
    agent_info: "A2AAgentInfo",
    phase: str,
    event_count: int = 0,
) -> None:
    if getattr(exc, "_nexent_timeout_warning_logged", False):
        return
    logger.warning(
        "event=%s agent_id=%s protocol=%s timeout_seconds=%.3f "
        "phase=%s event_count=%d error_type=%s",
        event,
        agent_info.agent_id,
        agent_info.protocol_type,
        agent_info.timeout,
        phase,
        event_count,
        type(exc).__name__,
    )
    try:
        setattr(exc, "_nexent_timeout_warning_logged", True)
    except Exception:
        pass


@dataclass
class A2AAgentInfo:
    """Configuration for an external A2A agent."""
    agent_id: str
    name: str
    url: str
    api_key: Optional[str] = None
    transport_type: str = "http-streaming"
    protocol_version: str = "1.0"
    protocol_type: str = PROTOCOL_JSONRPC
    timeout: float = 900.0
    raw_card: Optional[Dict[str, Any]] = None
    custom_headers: Optional[Dict[str, str]] = None
    ssl_verify: bool = True
    invocation_name: Optional[str] = None

    def get_protocol_type(self) -> str:
        """Get the protocol type for calling this agent.

        Returns:
            'JSONRPC', 'HTTP+JSON', or 'GRPC' from database field.
        """
        return self.protocol_type

    def request_headers(self) -> Dict[str, str]:
        """Resolve stored authentication for an outgoing A2A request."""
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "A2A-Version": "1.0",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if self.custom_headers:
            headers.update(self.custom_headers)
        return headers

    def supports_streaming(self) -> bool:
        if self.transport_type != "http-streaming" or self.protocol_type not in {PROTOCOL_JSONRPC, PROTOCOL_HTTP_JSON}:
            return False
        card = self.raw_card or {}
        capabilities = card.get("capabilities") or {}
        if "streaming" in capabilities:
            return capabilities["streaming"] is True
        return any(
            interface.get("protocolBinding") == self.protocol_type
            and (interface.get("capabilities") or {}).get("streaming") is True
            for interface in card.get("supportedInterfaces") or []
        )

    def get_skills_description(self) -> str:
        """Generate a description with capabilities from raw_card."""
        skills = []
        if self.raw_card:
            skills = self.raw_card.get("skills", [])

        if not skills:
            return f"External A2A agent: {self.name}"

        # Build capability description
        capability_names = [skill.get("name", "") for skill in skills if skill.get("name")]
        capability_str = "、".join(capability_names) if capability_names else ""

        # Build examples
        examples_lines = []
        for skill in skills:
            examples = skill.get("examples", [])
            if examples:
                examples_lines.extend(examples[:2])

        examples_section = ""
        if examples_lines:
            examples_str = ', '.join(f'"{ex}"' for ex in examples_lines[:6])
            examples_section = f"\n调用示例: {examples_str}"

        return f"External A2A agent: {self.name} [Capabilities: {capability_str}]{examples_section}"


class ExternalA2AAgentProxy:
    """Proxy for calling external A2A agents.

    This class provides methods to invoke external A2A agents
    using the A2A protocol (JSON-RPC 2.0).
    """

    def __init__(
        self,
        agent_info: A2AAgentInfo,
        stop_event: Optional[Event] = None,
        cancellation_scope: Optional[RunCancellationScope] = None,
    ):
        """Initialize the A2A agent proxy.

        Args:
            agent_info: Configuration for the external A2A agent.
            stop_event: Optional stop event for cancellation.
        """
        self.agent_info = agent_info
        self.cancellation_scope = cancellation_scope
        self.stop_event = (
            cancellation_scope.stop_event
            if cancellation_scope is not None
            else stop_event or Event()
        )
        self._client: Optional[httpx.AsyncClient] = None
        self._active_loop: Optional[asyncio.AbstractEventLoop] = None
        self._active_task: Optional[asyncio.Task] = None
        self._active_token = None
        self._client_closed = True
        self._state_lock = Lock()

    async def __aenter__(self):
        # Configure httpx explicitly to match curl behavior
        # - HTTP/2 disabled to use HTTP/1.1 like curl
        # - trust_env=False to ignore proxy env vars
        # - limits configured for connection pool
        self._client = httpx.AsyncClient(
            verify=self.agent_info.ssl_verify,
            timeout=httpx.Timeout(self.agent_info.timeout),
            http2=False,  # Force HTTP/1.1 like curl
            limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
            trust_env=False,  # Ignore HTTP_PROXY env vars
            follow_redirects=True,
        )
        with self._state_lock:
            self._client_closed = False
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self._close_client_once()

    async def _close_client_once(self) -> None:
        with self._state_lock:
            if self._client_closed:
                return
            self._client_closed = True
            client = self._client
        if client is not None:
            await client.aclose()

    def _activate_call(self):
        loop = asyncio.get_running_loop()
        task = asyncio.current_task()
        with self._state_lock:
            self._active_loop = loop
            self._active_task = task
        if self.cancellation_scope is None:
            return None
        token = self.cancellation_scope.register_closer(self.cancel_active)
        with self._state_lock:
            self._active_token = token
        return token

    def _deactivate_call(self, token) -> None:
        if token is not None and self.cancellation_scope is not None:
            self.cancellation_scope.unregister_closer(token)
        with self._state_lock:
            if self._active_token is token:
                self._active_token = None
            self._active_loop = None
            self._active_task = None

    def cancel_active(self) -> None:
        self.stop_event.set()
        with self._state_lock:
            loop = self._active_loop
            task = self._active_task
        if loop is None or loop.is_closed():
            return
        if task is not None:
            loop.call_soon_threadsafe(task.cancel)
        close_coro = self._close_client_once()
        try:
            asyncio.run_coroutine_threadsafe(close_coro, loop)
        except RuntimeError:
            # The event loop may close between the state check and submission.
            # Explicitly close the coroutine to avoid leaking it in that race.
            close_coro.close()

    def _build_headers(self) -> Dict[str, str]:
        """Build HTTP headers for A2A requests."""
        return self.agent_info.request_headers()

    def _build_message_payload(
        self,
        query: str,
        context: Optional[Dict[str, Any]] = None,
        history: Optional[List[Dict[str, str]]] = None
    ) -> Dict[str, Any]:
        """Build A2A message payload.

        Args:
            query: The user query.
            context: Optional context metadata.
            history: Optional conversation history.

        Returns:
            A2A message payload dict.
        """
        message = {
            "message_id": f"msg_{uuid.uuid4().hex}",
            "role": "ROLE_USER",
            "parts": [{"text": query}]
        }

        payload: Dict[str, Any] = {
            "message": message
        }

        if context is not None:
            message["metadata"] = deepcopy(context)

        if history:
            payload["history"] = history

        return payload

    def _get_endpoint_url(self, protocol_type: str, streaming: bool = False) -> str:
        """Get the endpoint URL for the A2A agent.

        Args:
            protocol_type: Protocol type (JSONRPC, HTTP+JSON, GRPC).
            streaming: Whether this is a streaming request.

        Returns:
            Complete endpoint URL.
        """
        base_url = self.agent_info.url.rstrip("/")

        # HTTP+JSON protocol requires /message:send or /message:stream path
        if protocol_type == "HTTP+JSON":
            base_url = base_url.removesuffix("/message:send").removesuffix("/message:stream")
            return f"{base_url}/message:{'stream' if streaming else 'send'}"

        # JSONRPC and other protocols use base URL directly
        return base_url

    async def call(
        self,
        query: str,
        history: Optional[List[Dict[str, str]]] = None,
        context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Call external A2A agent (non-streaming).

        Args:
            query: The user query.
            history: Optional conversation history.
            context: Optional context metadata.

        Returns:
            A2A response dict.

        Raises:
            httpx.HTTPError: On request failure.
        """
        if not self._client:
            raise RuntimeError("Client not initialized. Use async context manager.")

        protocol_type = self.agent_info.get_protocol_type()
        endpoint_url = self._get_endpoint_url(protocol_type)

        if protocol_type == PROTOCOL_JSONRPC:
            # JSON-RPC 2.0 format
            payload = self._build_message_payload(query, context, history)
            request_body = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "SendMessage",
                "params": payload
            }
        else:
            # HTTP+JSON (REST) format - direct message payload
            request_body = self._build_message_payload(query, context, history)

        headers = self._build_headers()

        token = self._activate_call()
        try:
            async with asyncio.timeout(self.agent_info.timeout):
                parsed_url = urlparse(endpoint_url)
                logger.info(f"[A2A-SDK] Connecting to host={parsed_url}, port={parsed_url.port or 80}")
                logger.info(
                    "[A2A-SDK] Sending non-streaming request: protocol=%s, url=%s",
                    protocol_type,
                    endpoint_url,
                )
                response = await self._client.post(
                    endpoint_url,
                    json=request_body,
                    headers=headers,
                    timeout=self.agent_info.timeout
                )
                logger.info(f"[A2A-SDK] Response status: {response.status_code}")
                logger.info(f"[A2A-SDK] Response headers: {dict(response.headers)}")
                response.raise_for_status()
                return response.json()

        except (httpx.TimeoutException, TimeoutError) as e:
            _log_timeout_once(
                e,
                event="a2a_request_timeout",
                agent_info=self.agent_info,
                phase="initial_response",
            )
            raise
        except httpx.HTTPStatusError as e:
            logger.error(f"A2A HTTP error for {self.agent_info.name}: status={e.response.status_code}, response_body={e.response.text[:500]}")
            raise
        except Exception as e:
            logger.error(f"A2A request failed for {self.agent_info.name}: {e}")
            raise
        finally:
            self._deactivate_call(token)

    def sync_call(
        self,
        query: str,
        history: Optional[List[Dict[str, str]]] = None,
        context: Optional[Dict[str, Any]] = None,
        *,
        on_preview: Optional[Callable[[str], None]] = None,
    ) -> str:
        """Synchronous wrapper for calling external A2A agent.

        This method runs the async call in a new event loop.

        Args:
            query: The user query.
            history: Optional conversation history.
            context: Optional context metadata.
            on_preview: Receives the current text when a remote artifact changes.

        Returns:
            Extracted text response from the external agent.
        """
        async def execute():
            async with self as proxy:
                if self.agent_info.supports_streaming():
                    return await proxy._collect_streaming_answer(query, history, context, on_preview)
                response = await proxy.call(query, history, context)
                return proxy.extract_text_from_response(response)

        def run_in_new_loop():
            return asyncio.run(execute())

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            # No running loop, create and use new one directly
            return run_in_new_loop()
        else:
            # A synchronous tool call can run inside the Agent event loop.
            # Route the private event loop through the isolated tool lane.
            manager = get_current_thread_manager()
            if manager is None:
                from nexent.core.concurrency.helpers import get_fallback_thread_manager

                manager = get_fallback_thread_manager()
            return manager.run_sync(
                "model-tool-io",
                ManagedTaskSpec(
                    task_name="a2a-sync-call",
                    owner="nexent.core.agents.resources.a2a",
                    close_hook=self.cancel_active,
                ),
                run_in_new_loop,
                timeout=self.agent_info.timeout,
            )

    TERMINAL_STATE_KEYWORDS = frozenset(("COMPLETED", "FAILED", "CANCELED", "REJECTED"))

    def _build_request_body(
        self,
        protocol_type: str,
        query: str,
        history: Optional[List[Dict[str, str]]] = None,
        context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Build request body for streaming call based on protocol type."""
        payload = self._build_message_payload(query, context, history)
        if protocol_type == PROTOCOL_JSONRPC:
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "SendStreamingMessage",
                "params": payload
            }
        return payload

    async def _iter_sse_events(self, response) -> AsyncIterator[Dict[str, Any]]:
        """Parse SSE lines from HTTP response and yield events until terminal state."""
        async for line in response.aiter_lines():
            if not line.startswith("data: "):
                continue
            data_str = line[6:].strip()
            if not data_str:
                continue
            try:
                event = json.loads(data_str)
            except json.JSONDecodeError:
                logger.warning(f"Failed to parse SSE data: {data_str}")
                continue
            yield event
            result = event.get("result", event)
            if "statusUpdate" in result:
                state = result["statusUpdate"].get("status", {}).get("state", "")
                if any(kw in state for kw in self.TERMINAL_STATE_KEYWORDS):
                    break

    async def call_streaming(
        self,
        query: str,
        history: Optional[List[Dict[str, str]]] = None,
        context: Optional[Dict[str, Any]] = None
    ):
        """Call external A2A agent with streaming response.

        Args:
            query: The user query.
            history: Optional conversation history.
            context: Optional context metadata.

        Yields:
            A2A task events (taskProgress, taskStatusUpdate, taskArtifact, etc.).
        """
        if not self._client:
            raise RuntimeError("Client not initialized. Use async context manager.")

        protocol_type = self.agent_info.get_protocol_type()
        endpoint_url = self._get_endpoint_url(protocol_type, streaming=True)
        request_body = self._build_request_body(protocol_type, query, history, context)
        headers = self._build_headers()
        received_event_count = 0

        logger.info(
            f"[A2A-SDK] === Calling external A2A agent (streaming) === "
            f"name={self.agent_info.name}, protocol={protocol_type}, "
            f"url={endpoint_url}"
        )

        token = self._activate_call()
        try:
            async with asyncio.timeout(self.agent_info.timeout):
                async with self._client.stream(
                    "POST",
                    endpoint_url,
                    json=request_body,
                    headers=headers,
                    timeout=self.agent_info.timeout
                ) as response:
                    response.raise_for_status()
                    async with aclosing(self._iter_sse_events(response)) as events:
                        async for event in events:
                            received_event_count += 1
                            yield event

        except (httpx.TimeoutException, TimeoutError) as e:
            _log_timeout_once(
                e,
                event="a2a_stream_timeout",
                agent_info=self.agent_info,
                phase="initial_chunk" if received_event_count == 0 else "next_chunk",
                event_count=received_event_count,
            )
            yield {
                "statusUpdate": {
                    "status": {
                        "state": "TASK_STATE_FAILED",
                        "message": f"Timeout after {self.agent_info.timeout:.3f} seconds",
                    }
                }
            }
        except httpx.HTTPStatusError as e:
            logger.error(f"A2A streaming HTTP error for {self.agent_info.name}: {e.response.status_code}")
            yield {"statusUpdate": {"status": {"state": "TASK_STATE_FAILED", "message": f"HTTP {e.response.status_code}"}}}
        finally:
            self._deactivate_call(token)

    async def _collect_streaming_answer(self, query, history, context, on_preview):
        """Return one successful answer while publishing any artifact updates."""
        artifacts = {}
        async with aclosing(self.call_streaming(query, history, context)) as events:
            async for frame in events:
                if "error" in frame:
                    raise RuntimeError("Remote agent returned a streaming error")
                event = frame.get("result", frame)
                if "artifactUpdate" in event:
                    update = event["artifactUpdate"]
                    artifact = update["artifact"]
                    key = artifact["artifactId"]
                    fragment = "".join(part.get("text", "") for part in artifact.get("parts", []))
                    artifacts[key] = (artifacts.get(key, "") if update.get("append") else "") + fragment
                    if on_preview is not None:
                        on_preview("".join(artifacts.values()))
                    continue
                if text := self._extract_text_from_message_object(event.get("message") or {}):
                    return text
                status_update = event.get("statusUpdate") or event.get("task") or {}
                answer = self._terminal_task_answer(status_update, artifacts)
                if answer is not None:
                    return answer
        raise RuntimeError("Remote agent stream ended before completion")

    def _terminal_task_answer(self, task: Dict[str, Any], artifacts: Dict[str, str]) -> Optional[str]:
        """Use the same terminal Task snapshot for SendMessage and streaming responses."""
        state = task.get("status", {}).get("state", "").removeprefix("TASK_STATE_")
        if state not in self.TERMINAL_STATE_KEYWORDS:
            return None
        if state != "COMPLETED":
            raise RuntimeError(f"Remote agent did not complete ({state})")
        for artifact in task.get("artifacts", []):
            artifacts[artifact["artifactId"]] = "".join(part.get("text", "") for part in artifact.get("parts", []))
        return "".join(artifacts.values()) or self._find_text_in_status_message(task) or "No response received"

    def _find_agent_text_in_messages(self, result: Dict[str, Any]) -> Optional[str]:
        """Extract text from result.messages where role is ROLE_AGENT."""
        messages = result.get("messages", [])
        for msg in messages:
            if msg.get("role") == "ROLE_AGENT":
                for part in msg.get("parts", []):
                    if part.get("text"):
                        return part["text"]
        return None

    def _find_text_in_status_message(self, result: Dict[str, Any]) -> Optional[str]:
        """Extract text from result.status.message."""
        status = result.get("status", {})
        message = status.get("message")
        if not message:
            return None
        if isinstance(message, dict):
            for part in message.get("parts", []):
                if part.get("text"):
                    return part["text"]
        return str(message)

    def _extract_text_from_message_object(self, message_obj: Dict[str, Any]) -> Optional[str]:
        """Extract text from a message object (common in JSON-RPC responses).

        A2A JSON-RPC Message response:
            {"messageId": "...", "role": "ROLE_AGENT", "parts": [{"text": "...", "mediaType": "..."}]}
        """
        if message_obj.get("role") == "ROLE_AGENT":
            for part in message_obj.get("parts", []):
                if part.get("text"):
                    return part["text"]
        return None

    def extract_text_from_response(self, response: Dict[str, Any]) -> str:
        """Extract text content from A2A response.

        Args:
            response: A2A response dict.

        Returns:
            Extracted text string.
        """
        if "error" in response:
            error = response["error"]
            message = error.get("message", "Unknown error")
            raise RuntimeError(f"A2A agent error: {message}")

        result = response.get("result", response)

        # JSON-RPC SendMessage response: result = {"message": {...}}
        msg_obj = result.get("message")
        if msg_obj and isinstance(msg_obj, dict):
            text = self._extract_text_from_message_object(msg_obj)
            if text:
                return text

        if isinstance(result.get("task"), dict):
            answer = self._terminal_task_answer(result["task"], {})
            if answer is not None:
                return answer

        # Legacy task responses have status or messages directly on the result.
        text = self._find_agent_text_in_messages(result)
        if text is not None:
            return text

        text = self._find_text_in_status_message(result)
        if text is not None:
            return text

        return json.dumps(result, ensure_ascii=False)

    def _extract_text_from_parts(self, parts: List[Dict[str, Any]], accumulated: List[str]) -> Optional[str]:
        """Extract text from parts list, appending only new text to accumulated list."""
        for part in parts:
            if part.get("text"):
                text = part["text"]
                if text and text not in accumulated:
                    accumulated.append(text)
                    return text
        return None

    def _extract_text_from_status_message(
        self,
        status: Dict[str, Any],
        accumulated: List[str]
    ) -> Optional[str]:
        """Extract text from status.message field, appending only new text to accumulated."""
        if "message" not in status:
            return None
        message = status["message"]
        if isinstance(message, dict):
            return self._extract_text_from_parts(message.get("parts", []), accumulated)
        text = str(message)
        if text and text not in accumulated:
            accumulated.append(text)
            return text
        return None

    def _handle_completed_state(self, status: Dict[str, Any], accumulated: List[str]) -> Optional[str]:
        """Handle TASK_STATE_COMPLETED: extract final message and return it."""
        return self._extract_text_from_status_message(status, accumulated)

    def _handle_error_state(
        self,
        status: Dict[str, Any],
        accumulated: List[str]
    ) -> Optional[str]:
        """Handle FAILED/CANCELED state: yield error text and return break signal."""
        message = status.get("message", "")
        if not message:
            return None
        error_text = f"[Error: {message}]"
        if error_text not in accumulated:
            accumulated.append(error_text)
            return error_text
        return None

    def extract_text_from_events(self, events) -> str:
        """Extract accumulated text from streaming events.

        A2A 1.0 format: events are keyed by type (artifactUpdate, statusUpdate).

        Args:
            events: Async iterator of A2A task events.

        Yields:
            Text chunks as they arrive.
        """
        accumulated: List[str] = []

        async def process():
            async for event in events:
                if "artifactUpdate" in event:
                    artifact = event["artifactUpdate"].get("artifact", {})
                    text = self._extract_text_from_parts(artifact.get("parts", []), accumulated)
                    if text:
                        yield text

                elif "statusUpdate" in event:
                    status = event["statusUpdate"].get("status", {})
                    state = status.get("state", "")
                    if state == "TASK_STATE_COMPLETED":
                        final_text = self._handle_completed_state(status, accumulated)
                        if final_text:
                            yield final_text
                        break
                    if state in ("TASK_STATE_FAILED", "TASK_STATE_CANCELED"):
                        error_text = self._handle_error_state(status, accumulated)
                        if error_text:
                            yield error_text
                        break

        return process()


class A2AAgentProxyTool:
    """Tool wrapper for external A2A agent invocation.

    This class wraps ExternalA2AAgentProxy to be used as a tool
    in the Nexent agent framework.
    """

    name = "call_external_a2a_agent"
    description = """Call an external A2A agent as a sub-agent.
Input should be a JSON object with the following fields:
- agent_id: The external agent ID (string)
- query: The task description or question (string)
- history: Optional conversation history (array of {role, content} objects)
- stream: Whether to use streaming mode (boolean, default: false)

Returns the external agent's response."""

    def __init__(
        self,
        agent_configs: List[A2AAgentInfo],
        stop_event: Optional[Event] = None,
        observer: Optional[Any] = None,
        cancellation_scope: Optional[RunCancellationScope] = None,
    ):
        """Initialize the A2A agent proxy tool.

        Args:
            agent_configs: List of external A2A agent configurations.
            stop_event: Optional stop event for cancellation.
            observer: Optional message observer for logging.
        """
        self.agent_configs = {agent.agent_id: agent for agent in agent_configs}
        self.cancellation_scope = cancellation_scope
        self.stop_event = (
            cancellation_scope.stop_event
            if cancellation_scope is not None
            else stop_event or Event()
        )
        self.observer = observer

    def _parse_forward_input(self, input_str: str) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Parse and validate input JSON. Returns (input_data, error_json_string)."""
        try:
            if isinstance(input_str, str):
                input_data = json.loads(input_str)
            else:
                input_data = input_str
            return input_data, None
        except json.JSONDecodeError as e:
            return None, json.dumps({"error": f"Invalid JSON: {str(e)}"})

    def _validate_forward_args(
        self,
        input_data: Dict[str, Any]
    ) -> tuple[Optional[str], Optional[str], Optional[List], Optional[bool], Optional[str]]:
        """Validate required fields. Returns (agent_id, query, history, use_stream, error_json_string)."""
        agent_id = input_data.get("agent_id")
        query = input_data.get("query")
        history = input_data.get("history", [])
        use_stream = input_data.get("stream", False)

        if not agent_id:
            return None, None, None, None, json.dumps({"error": "agent_id is required"})
        if not query:
            return None, None, None, None, json.dumps({"error": "query is required"})
        agent_info = self.agent_configs.get(agent_id)
        if not agent_info:
            return None, None, None, None, json.dumps({"error": f"Agent {agent_id} not found"})
        return agent_id, query, history, use_stream, None

    async def _execute_forward(
        self,
        agent_info: A2AAgentInfo,
        query: str,
        history: Optional[List],
        use_stream: bool
    ) -> str:
        """Execute A2A call and return accumulated text response."""
        async with ExternalA2AAgentProxy(
            agent_info,
            self.stop_event,
            cancellation_scope=self.cancellation_scope,
        ) as proxy:
            if use_stream:
                result_parts = []
                async for text in proxy.extract_text_from_events(proxy.call_streaming(query, history)):
                    result_parts.append(text)
                    if self.observer:
                        self.observer.append_message(text)
                return "".join(result_parts) if result_parts else "No response received"
            else:
                response = await proxy.call(query, history)
                return proxy.extract_text_from_response(response)

    def forward(self, input_str: str) -> str:
        """Execute the tool with the given input.

        Args:
            input_str: JSON string with agent_id and query.

        Returns:
            External agent's response as string.
        """
        input_data, err = self._parse_forward_input(input_str)
        if err:
            logger.error(f"Failed to parse input JSON: {err}")
            return err

        _, query, history, use_stream, err = self._validate_forward_args(input_data)
        if err:
            return err

        agent_info = self.agent_configs.get(input_data["agent_id"])

        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                return loop.run_until_complete(
                    self._execute_forward(agent_info, query, history, use_stream)
                )
            finally:
                loop.close()
        except Exception as e:
            if _is_timeout_error(e):
                _log_timeout_once(
                    e,
                    event="a2a_request_timeout",
                    agent_info=agent_info,
                    phase="sync_bridge",
                )
            else:
                logger.error(f"A2A agent call failed: {e}", exc_info=True)
            return json.dumps({"error": f"Call failed: {str(e)}"})

    def add_agent(self, agent_info: A2AAgentInfo) -> None:
        """Add or update an external agent configuration.

        Args:
            agent_info: External A2A agent configuration.
        """
        self.agent_configs[agent_info.agent_id] = agent_info

    def remove_agent(self, agent_id: str) -> bool:
        """Remove an external agent configuration.

        Args:
            agent_id: Agent ID to remove.

        Returns:
            True if removed, False if not found.
        """
        if agent_id in self.agent_configs:
            del self.agent_configs[agent_id]
            return True
        return False

    def list_agents(self) -> List[Dict[str, str]]:
        """List all configured external agents.

        Returns:
            List of agent info dicts.
        """
        return [
            {
                "agent_id": info.agent_id,
                "name": info.name,
                "url": info.url,
                "transport_type": info.transport_type
            }
            for info in self.agent_configs.values()
        ]


class ExternalA2AAgentWrapper:
    """Wrapper for external A2A agents to be used as managed agents.

    This wrapper makes external A2A agents callable like local agents,
    allowing the model to use syntax like: agent_name(task="...")

    The wrapper implements the same interface as CoreAgent so that
    the parent agent can treat it as a sub-agent.
    """

    def __init__(
        self,
        agent_info: A2AAgentInfo,
        stop_event: Optional[Event] = None,
        observer: Optional[Any] = None,
        cancellation_scope: Optional[RunCancellationScope] = None,
        user_context: Optional[Dict[str, Any]] = None,
        require_remote_isolation: bool = False,
    ):
        """Initialize the external A2A agent wrapper.

        Args:
            agent_info: Configuration for the external A2A agent.
            stop_event: Optional stop event for cancellation.
            observer: Optional message observer for logging.
            cancellation_scope: Optional run-scoped cancellation registry.
            user_context: Optional caller user context (tenant/user/groups)
                forwarded to the external agent via message metadata so it
                can authorize before accessing data.
        """
        self.name = agent_info.invocation_name or allocate_external_agent_names(
            [(agent_info.agent_id, agent_info.name)]
        )[str(agent_info.agent_id)]
        self.display_name = agent_info.name
        # Use skills description if available
        self.description = agent_info.get_skills_description()
        self.agent_info = agent_info
        self.cancellation_scope = cancellation_scope
        self.stop_event = (
            cancellation_scope.stop_event
            if cancellation_scope is not None
            else stop_event or Event()
        )
        self.observer = observer
        self._runtime_metadata: Dict[str, Any] = {}
        self._user_context: Dict[str, Any] = deepcopy(user_context or {})
        self._require_remote_isolation = require_remote_isolation
        # Required by smolagents for managed agents
        self.inputs = {
            "task": {"type": "string", "description": "Task description for the external agent."},
            "additional_args": {
                "type": "object",
                "description": "Additional arguments (history, etc.)",
                "nullable": True,
            },
        }
        self.output_type = "string"

    def get_runtime_metadata(self) -> Dict[str, Any]:
        """Return an isolated copy of metadata attached to the current run."""
        return deepcopy(self._runtime_metadata)

    def set_runtime_metadata(self, metadata: Optional[Dict[str, Any]]) -> None:
        """Attach one run's metadata without retaining caller-owned references."""
        if metadata is not None and not isinstance(metadata, dict):
            raise TypeError("runtime metadata must be a dictionary")
        self._runtime_metadata = deepcopy(metadata or {})

    def __call__(self, task: str = None, **kwargs) -> str:
        """Call external A2A agent synchronously.

        This method is called by the parent agent's Python execution
        when the model outputs: agent_name(task="...")

        Args:
            task: The task description string.
            **kwargs: Additional arguments (history, etc.)

        Returns:
            The external agent's response as string.
        """
        check_remote_isolation(self._require_remote_isolation)
        history = kwargs.get("history", [])
        query = task or kwargs.get("query", "")

        if not query:
            return "Error: No task provided"

        proxy = ExternalA2AAgentProxy(
            self.agent_info, stop_event=self.stop_event, cancellation_scope=self.cancellation_scope,
        )
        streaming = self.agent_info.supports_streaming()
        try:
            context = self.get_runtime_metadata()
            # ``user_context`` is reserved for the authenticated snapshot.
            # Never forward a same-named value supplied through chat metadata.
            context.pop("user_context", None)
            if self._user_context:
                context["user_context"] = deepcopy(self._user_context)
            if not streaming:
                return proxy.sync_call(query, history, context=context)
            preview = A2AAnswerPreview(self._publish_preview)
            answer = normalize_public_answer(proxy.sync_call(query, history, context=context, on_preview=preview.update))
            if self.observer is not None:
                self.observer.complete_final_answer(self.display_name, answer)
            return answer
        except Exception as e:
            if _is_timeout_error(e):
                _log_timeout_once(
                    e,
                    event="a2a_request_timeout",
                    agent_info=self.agent_info,
                    phase="sync_bridge",
                )
            else:
                logger.error("External A2A agent '%s' call failed (%s)", self.name, type(e).__name__)
            if streaming and self.observer is not None:
                self.observer.add_message(self.display_name, ProcessType.ERROR, "A2A request failed")
            return f"Error: {str(e)}"

    def _publish_preview(self, text, step_id):
        if self.observer is not None:
            self.observer.add_answer_preview(text, step_id=step_id)

    def run(self, task: str = None, **kwargs) -> str:
        """Run external agent and return result (alias for __call__).

        Args:
            task: The task description string.
            **kwargs: Additional arguments.

        Returns:
            The external agent's response as string.
        """
        return self(task, **kwargs)
