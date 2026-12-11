# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for A2A Server Service - Message Handling.

This module contains tests for:
- _store_user_message, _store_agent_response, _store_error_response methods
- _collect_stream_text method
- handle_message_send, handle_message_stream error cases
- helper functions
"""
import importlib
import sys

import importlib
import sys

import pytest
pytest_plugins = ['pytest_asyncio']
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
import json


class TestStoreUserMessage:
    """Test class for _store_user_message method."""

    def test_store_user_message_with_parts(self):
        """Test storing user message with parts."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        message_obj = {
            "parts": [
                {"type": "text", "text": "Hello, how are you?"}
            ]
        }

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.create_message.return_value = MagicMock()

            service._store_user_message("task_123", message_obj, "test-endpoint")

            mock_db.create_message.assert_called_once()
            call_kwargs = mock_db.create_message.call_args.kwargs
            assert call_kwargs["task_id"] == "task_123"
            assert call_kwargs["role"] == "ROLE_USER"
            assert call_kwargs["parts"] == message_obj["parts"]

    def test_store_user_message_with_text_field(self):
        """Test storing user message using text field when no parts."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        message_obj = {
            "text": "Just a text message"
        }

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.create_message.return_value = MagicMock()

            service._store_user_message("task_123", message_obj, "test-endpoint")

            mock_db.create_message.assert_called_once()
            call_kwargs = mock_db.create_message.call_args.kwargs
            expected_parts = [{"text": "Just a text message"}]
            assert call_kwargs["parts"] == expected_parts

    def test_store_user_message_empty(self):
        """Test storing empty user message."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        message_obj = {}

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.create_message.return_value = MagicMock()

            service._store_user_message("task_123", message_obj, "test-endpoint")

            mock_db.create_message.assert_called_once()
            call_kwargs = mock_db.create_message.call_args.kwargs
            assert call_kwargs["parts"] == []


class TestStoreAgentResponse:
    """Test class for _store_agent_response method."""

    def test_store_agent_response_success(self):
        """Test storing successful agent response."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.create_message.return_value = MagicMock()
            mock_db.update_task_state.return_value = MagicMock()

            service._store_agent_response("task_123", "Hello, I am fine!", "test-endpoint")

            mock_db.create_message.assert_called_once()
            call_kwargs = mock_db.create_message.call_args.kwargs
            assert call_kwargs["role"] == "ROLE_AGENT"
            assert call_kwargs["parts"][0]["text"] == "Hello, I am fine!"

            mock_db.update_task_state.assert_called_once()
            call_kwargs = mock_db.update_task_state.call_args.kwargs
            assert call_kwargs["task_id"] == "task_123"
            assert call_kwargs["task_state"] == "TASK_STATE_COMPLETED"

    def test_store_agent_response_empty_text(self):
        """Test storing empty agent response."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.create_message.return_value = MagicMock()
            mock_db.update_task_state.return_value = MagicMock()

            service._store_agent_response("task_123", "", "test-endpoint")

            mock_db.create_message.assert_called_once()
            call_kwargs = mock_db.create_message.call_args.kwargs
            assert call_kwargs["parts"] == []

    def test_store_agent_response_no_task_id(self):
        """Test storing agent response without task_id (no state update)."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.create_message.return_value = MagicMock()

            service._store_agent_response(None, "Hello", "test-endpoint")

            mock_db.create_message.assert_called_once()
            mock_db.update_task_state.assert_not_called()


class TestStoreErrorResponse:
    """Test class for _store_error_response method."""

    def test_store_error_response(self):
        """Test storing error response."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.create_message.return_value = MagicMock()
            mock_db.update_task_state.return_value = MagicMock()

            service._store_error_response("task_123", "Something went wrong", "test-endpoint")

            mock_db.create_message.assert_called_once()
            call_kwargs = mock_db.create_message.call_args.kwargs
            assert call_kwargs["role"] == "ROLE_AGENT"
            assert "Error: Something went wrong" in call_kwargs["parts"][0]["text"]
            assert call_kwargs["metadata"]["error"] is True

            mock_db.update_task_state.assert_called_once()
            call_kwargs = mock_db.update_task_state.call_args.kwargs
            assert call_kwargs["task_state"] == "TASK_STATE_FAILED"

    def test_store_error_response_no_task_id(self):
        """Test storing error response without task_id."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.create_message.return_value = MagicMock()

            service._store_error_response(None, "Error message", "test-endpoint")

            mock_db.create_message.assert_called_once()
            mock_db.update_task_state.assert_not_called()


class TestCollectStreamText:
    """Test class for _collect_stream_text method."""

    @pytest.mark.asyncio
    async def test_collect_stream_text_success(self):
        """Test collecting text from stream response."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        chunks = [
            'data: {"content": "Hello"}',
            'data: {"content": " World"}',
            'data: {"content": "!"}'
        ]

        mock_stream = MagicMock()
        mock_stream.body_iterator = AsyncMockIterator(chunks)

        with patch.object(service.adapter, "extract_stream_chunk", side_effect=["Hello", " World", "!"]):
            result = await service._collect_stream_text(mock_stream)

            assert result == "Hello World!"

    @pytest.mark.asyncio
    async def test_collect_stream_text_with_bytes(self):
        """Test collecting text from stream with bytes chunks."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        chunks = [b'data: {"content": "Test"}']

        mock_stream = MagicMock()
        mock_stream.body_iterator = AsyncMockIterator(chunks)

        with patch.object(service.adapter, "extract_stream_chunk", return_value="Test"):
            result = await service._collect_stream_text(mock_stream)

            assert result == "Test"

    @pytest.mark.asyncio
    async def test_collect_stream_text_skips_invalid_json(self):
        """Test collecting text skips invalid JSON."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        chunks = [
            'data: {"content": "Valid"}',
            'data: invalid json',
            'data: {"content": "More"}'
        ]

        mock_stream = MagicMock()
        mock_stream.body_iterator = AsyncMockIterator(chunks)

        with patch.object(service.adapter, "extract_stream_chunk", side_effect=["Valid", "More"]):
            result = await service._collect_stream_text(mock_stream)

            assert result == "ValidMore"

    @pytest.mark.asyncio
    async def test_collect_stream_text_skips_empty_data(self):
        """Test collecting stream text skips empty data."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        chunks = [
            'data: {"content": "Start"}',
            'data: ',
            'data: {"content": "End"}'
        ]

        mock_stream = MagicMock()
        mock_stream.body_iterator = AsyncMockIterator(chunks)

        with patch.object(service.adapter, "extract_stream_chunk", side_effect=["Start", "End"]):
            result = await service._collect_stream_text(mock_stream)

            assert result == "StartEnd"

    @pytest.mark.asyncio
    async def test_collect_stream_events_preserves_raw_event_objects(self):
        """Test collecting stream events preserves event fields and order."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        first_event = {"type": "model_output_thinking", "content": "internal"}
        second_event = {"type": "final_answer", "content": "answer"}
        mock_stream = MagicMock()
        mock_stream.body_iterator = AsyncMockIterator([
            f"data: {json.dumps(first_event)}\n\n",
            f"data: {json.dumps(second_event)}\n\n",
        ])

        result = await service._collect_stream_events(mock_stream)

        assert result == [first_event, second_event]

    def test_build_agent_run_event_parts_keeps_each_event_separate(self):
        """Test each raw event becomes a separate JSON data part."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        events = [
            {"type": "model_output_thinking", "content": "internal"},
            {"type": "final_answer", "content": "answer"},
        ]

        result = service._build_agent_run_event_parts(events)

        assert [part["data"] for part in result] == events
        assert all(part["mediaType"] == "application/json" for part in result)

    def test_coalesce_consecutive_events_with_same_type(self):
        """Test adjacent same-type string events are combined."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        events = [
            {"type": "model_output_deep_thinking", "content": "我们"},
            {"type": "model_output_deep_thinking", "content": "需要"},
            {"type": "step_count", "content": "\n**步骤 1** \n"},
            {"type": "model_output_deep_thinking", "content": "搜索"},
        ]

        assert service._coalesce_consecutive_events(events) == [
            {"type": "model_output_deep_thinking", "content": "我们需要"},
            {"type": "step_count", "content": "\n**步骤 1** \n"},
            {"type": "model_output_deep_thinking", "content": "搜索"},
        ]

    def test_coalesce_does_not_merge_events_with_different_metadata(self):
        """Test same-type events with different metadata stay separate."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        events = [
            {"type": "model_output_deep_thinking", "step": 1, "content": "a"},
            {"type": "model_output_deep_thinking", "step": 2, "content": "b"},
        ]

        assert service._coalesce_consecutive_events(events) == events

    def test_coalesce_does_not_merge_non_string_content(self):
        """Test events with structured content stay separate."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        events = [
            {"type": "tool", "content": {"name": "search"}},
            {"type": "tool", "content": {"name": "search"}},
        ]

        assert service._coalesce_consecutive_events(events) == events

    def test_extract_final_answer_ignores_non_final_events(self):
        """Test only final_answer events are used for persistence text."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        events = [
            {"type": "model_output_thinking", "content": "internal"},
            {"type": "final_answer", "content": "first"},
            {"type": "final_answer", "content": "second"},
        ]

        assert service._extract_final_answer(events) == "firstsecond"

    @pytest.mark.asyncio
    async def test_collect_stream_events_skips_non_sse_and_non_dict_payloads(self):
        """Test event collection handles bytes, empty data, invalid JSON, and non-dicts."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        process = {"type": "model_output_thinking", "content": "checking", "step_id": "step-1"}
        valid_event = {"type": "final_answer", "content": "done", "answer_phase": "delta"}
        mock_stream = MagicMock()
        mock_stream.body_iterator = AsyncMockIterator([
            b"event: ignored\n\n",
            "data: ",
            "data: invalid json",
            "data: [1, 2, 3]",
            f"data: {json.dumps(valid_event)}\n\n",
        ])

        assert await service._collect_stream_events(mock_stream) == [valid_event]

    @pytest.mark.asyncio
    async def test_runtime_error_body_read_failure_still_closes_stream(self, caplog):
        """Test runtime error body failures are logged and resources are closed."""
        from contracts.errors.exceptions import RuntimeUpstreamError
        from management.services.agent.a2a.service import A2AServerService

        class FailingBodyIterator:
            def __init__(self):
                self.closed = False

            def __aiter__(self):
                return self

            async def __anext__(self):
                raise RuntimeError("body read failed")

            async def aclose(self):
                self.closed = True

        service = A2AServerService()
        body_iterator = FailingBodyIterator()
        mock_stream = MagicMock(
            status_code=502,
            headers={"content-type": "application/json"},
            body_iterator=body_iterator,
        )

        with pytest.raises(RuntimeUpstreamError) as exc_info:
            await service._ensure_runtime_stream_success(mock_stream)

        assert exc_info.value.content == b""
        assert body_iterator.closed is True
        assert "Failed to read runtime error response body" in caplog.text

    @pytest.mark.asyncio
    async def test_close_stream_response_ignores_iterator_without_aclose(self):
        """Test response iterators without aclose remain compatible."""
        from management.services.agent.a2a.service import A2AServerService

        mock_stream = MagicMock()
        mock_stream.body_iterator = object()

        await A2AServerService._close_stream_response(mock_stream)

    @pytest.mark.asyncio
    async def test_close_stream_response_logs_close_failure(self, caplog):
        """Test close failures do not replace the A2A protocol response."""
        from management.services.agent.a2a.service import A2AServerService

        class FailingCloseIterator:
            async def aclose(self):
                raise RuntimeError("close failed")

        mock_stream = MagicMock()
        mock_stream.body_iterator = FailingCloseIterator()

        await A2AServerService._close_stream_response(mock_stream)

        assert "Failed to close runtime response stream" in caplog.text


class TestHandleMessageSend:
    """Test successful message:send execution paths."""

    @pytest.mark.asyncio
    async def test_handle_message_send_exposes_only_accepted_answer(self):
        """Test simple requests persist and expose only the accepted answer."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        server_agent = {"agent_id": 7, "tenant_id": "agent-tenant", "version": "1", "is_enabled": True}
        parsed_message = {"message": {"parts": [{"type": "text", "text": "hello"}]}}
        events = [
            {"type": "model_output_thinking", "content": "working"},
            {"type": "final_answer", "content": "", "answer_phase": "complete", "accepted_answer": "done"},
        ]
        stream_response = MagicMock(
            status_code=200,
            headers={},
            body_iterator=AsyncMockIterator([
                f"data: {json.dumps(events[0])}\n\n",
                f"data: {json.dumps(events[1])}\n\n",
            ]),
        )

        with patch.object(service, "_validate_endpoint", return_value=server_agent), \
                patch.object(service.adapter, "parse_a2a_message", return_value=parsed_message), \
                patch.object(service, "_resolve_task_id", return_value=(None, None, False)), \
                patch.object(service, "_store_user_message"), \
                patch.object(service, "_store_agent_response") as store_response, \
                patch.object(service.adapter, "build_agent_request", return_value={
                    "agent_id": 7, "query": "hello", "history": [], "is_debug": True
                }), \
                patch.object(service.adapter, "build_a2a_message_response", return_value={"ok": True}) as build_response, \
                patch(
                    "management.services.agent.a2a.service.forward_a2a_run",
                    new_callable=AsyncMock,
                    return_value=stream_response,
                ) as forward_run:
            result = await service.handle_message_send(
                "endpoint-1",
                {"message": {}},
                user_id="caller-user",
            )

        assert result == {"ok": True}
        store_response.assert_called_once_with(None, "done", "endpoint-1")
        build_response.assert_called_once()
        assert build_response.call_args.kwargs["text"] == "done"
        assert "parts" not in build_response.call_args.kwargs
        assert forward_run.call_args.kwargs["user_id"] == "caller-user"
        assert forward_run.call_args.kwargs["tenant_id"] == "agent-tenant"
        forwarded_request = forward_run.call_args.kwargs["agent_request"]
        assert forwarded_request.agent_id == 7
        assert forwarded_request.query == "hello"
        assert forwarded_request.history == []
        assert forwarded_request.is_debug is True

    @pytest.mark.asyncio
    async def test_handle_message_send_complex_request_builds_task_response(self):
        """Test complex requests return a completed task with an answer artifact."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        server_agent = {"agent_id": 7, "version": "1", "is_enabled": True}
        parsed_message = {"message": {"parts": []}, "history": [{"role": "user"}]}
        stream_response = MagicMock(
            status_code=200,
            headers={},
            body_iterator=AsyncMockIterator([
                'data: {"type": "final_answer", "content": "A"}',
                'data: {"type": "final_answer", "content": "B"}',
            ]),
        )

        with patch.object(service, "_validate_endpoint", return_value=server_agent), \
                patch.object(service.adapter, "parse_a2a_message", return_value=parsed_message), \
                patch.object(service, "_resolve_task_id", return_value=("task-1", "ctx-1", True)), \
                patch.object(service, "_store_user_message"), \
                patch.object(service, "_store_agent_response") as store_response, \
                patch.object(service.adapter, "build_agent_request", return_value={
                    "agent_id": 7, "query": "", "history": [], "is_debug": True
                }), \
                patch.object(service.adapter, "build_a2a_task_response", return_value={"task": True}) as build_response, \
                patch(
                    "management.services.agent.a2a.service.forward_a2a_run",
                    new_callable=AsyncMock,
                    return_value=stream_response,
                ) as forward_run:
            result = await service.handle_message_send(
                "endpoint-1",
                {"message": {}},
                user_id="caller-user",
                tenant_id="caller-tenant",
            )

        assert result == {"task": True}
        store_response.assert_called_once_with("task-1", "AB", "endpoint-1")
        assert build_response.call_args.kwargs["artifacts"] == [{"artifactId": "answer", "parts": [{"text": "AB"}]}]
        assert forward_run.call_args.kwargs["tenant_id"] == "caller-tenant"

    @pytest.mark.asyncio
    async def test_handle_message_send_maps_runtime_http_error_to_a2a_failure(self):
        """Runtime HTTP failures are closed, persisted, and returned as safe A2A errors."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        error_iterator = AsyncMockIterator([b'{"detail":"private runtime detail"}'])
        stream_response = MagicMock(
            status_code=503,
            headers={"content-type": "application/json"},
            body_iterator=error_iterator,
        )

        with patch.object(
            service,
            "_validate_endpoint",
            return_value={"agent_id": 7, "tenant_id": "agent-tenant", "version": "1", "is_enabled": True},
        ), patch.object(
            service.adapter,
            "parse_a2a_message",
            return_value={"message": {"parts": []}},
        ), patch.object(
            service,
            "_resolve_task_id",
            return_value=("task-1", "ctx-1", True),
        ), patch.object(service, "_store_user_message"), patch.object(
            service,
            "_store_error_response",
        ) as store_error, patch.object(
            service.adapter,
            "build_agent_request",
            return_value={"agent_id": 7, "query": "hello", "history": [], "is_debug": True},
        ), patch.object(
            service.adapter,
            "build_a2a_message_response",
            return_value={"failed": True},
        ), patch(
            "management.services.agent.a2a.service.forward_a2a_run",
            new_callable=AsyncMock,
            return_value=stream_response,
        ):
            result = await service.handle_message_send(
                "endpoint-1",
                {"message": {}},
                user_id="caller-user",
            )

        assert result == {"failed": True}
        store_error.assert_called_once_with(
            "task-1",
            "Runtime service returned HTTP 503",
            "endpoint-1",
        )
        assert error_iterator.closed is True

    @pytest.mark.asyncio
    async def test_handle_message_send_maps_runtime_timeout_to_a2a_failure(self):
        """Runtime transport failures remain A2A protocol failures without local fallback."""
        from contracts.errors.exceptions import RuntimeServiceTimeoutError
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()

        with patch.object(
            service,
            "_validate_endpoint",
            return_value={"agent_id": 7, "tenant_id": "agent-tenant", "version": "1", "is_enabled": True},
        ), patch.object(
            service.adapter,
            "parse_a2a_message",
            return_value={"message": {"parts": []}},
        ), patch.object(
            service,
            "_resolve_task_id",
            return_value=("task-1", "ctx-1", True),
        ), patch.object(service, "_store_user_message"), patch.object(
            service,
            "_store_error_response",
        ) as store_error, patch.object(
            service.adapter,
            "build_agent_request",
            return_value={"agent_id": 7, "query": "hello", "history": [], "is_debug": True},
        ), patch.object(
            service.adapter,
            "build_a2a_message_response",
            return_value={"failed": True},
        ), patch(
            "management.services.agent.a2a.service.forward_a2a_run",
            new_callable=AsyncMock,
            side_effect=RuntimeServiceTimeoutError("Runtime agent run request timed out"),
        ) as forward_run:
            result = await service.handle_message_send(
                "endpoint-1",
                {"message": {}},
                user_id="caller-user",
            )

        assert result == {"failed": True}
        store_error.assert_called_once_with(
            "task-1",
            "Runtime agent run request timed out",
            "endpoint-1",
        )
        forward_run.assert_awaited_once()


class TestHandleMessageStream:
    """Test successful message:stream execution paths."""

    @pytest.mark.asyncio
    async def test_handle_message_stream_filters_chunks_and_stores_final_answer(self):
        """Test streaming yields valid event artifacts and terminal status events."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        server_agent = {"agent_id": 7, "tenant_id": "agent-tenant", "version": "1", "is_enabled": True}
        parsed_message = {"message": {"parts": []}}
        process = {"type": "model_output_thinking", "content": "checking", "step_id": "step-1"}
        valid_event = {"type": "final_answer", "content": "done", "answer_phase": "delta"}
        stream_response = MagicMock(
            status_code=200,
            headers={},
            body_iterator=AsyncMockIterator([
                b"comment\n",
                b"data: invalid json",
                b"data: [1, 2]",
                f"data: {json.dumps(process)}",
                f"data: {json.dumps(valid_event)}",
                'data: {"type":"final_answer","content":"","answer_phase":"complete","accepted_answer":"done"}',
            ]),
        )

        with patch.object(service, "_validate_endpoint", return_value=server_agent), \
                patch.object(service.adapter, "parse_a2a_message", return_value=parsed_message), \
                patch.object(service, "_resolve_task_id", return_value=("task-1", "ctx-1", True)), \
                patch.object(service, "_store_user_message"), \
                patch.object(service, "_store_agent_response") as store_response, \
                patch.object(service.adapter, "build_agent_request", return_value={
                    "agent_id": 7, "query": "", "history": [], "is_debug": True
                }), \
                patch.object(service.adapter, "build_a2a_task_event", side_effect=lambda **kwargs: kwargs), \
                patch(
                    "management.services.agent.a2a.service.forward_a2a_run",
                    new_callable=AsyncMock,
                    return_value=stream_response,
                ) as forward_run:
            result = [
                event
                async for event in service.handle_message_stream(
                    "endpoint-1",
                    {"message": {}},
                    user_id="caller-user",
                )
            ]

        assert len(result) == 4
        assert result[0]["task"]["status"]["state"] == "TASK_STATE_WORKING"
        assert result[1]["artifactUpdate"]["artifact"] == {
            "artifactId": "execution-events", "parts": [{"mediaType": "application/json", "data": process}],
        }
        assert result[2]["artifactUpdate"]["artifact"] == {
            "artifactId": "answer", "parts": [{"text": "done"}],
        }
        assert result[-1]["data"]["status"]["state"] == "TASK_STATE_COMPLETED"
        store_response.assert_called_once_with("task-1", "done", "endpoint-1")
        assert forward_run.call_args.kwargs["user_id"] == "caller-user"
        assert forward_run.call_args.kwargs["tenant_id"] == "agent-tenant"

    @pytest.mark.asyncio
    async def test_handle_message_stream_maps_runtime_http_error_to_failed_status(self):
        """Runtime HTTP failures close the upstream and become A2A failed task events."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        error_iterator = AsyncMockIterator(["runtime unavailable"])
        stream_response = MagicMock(
            status_code=502,
            headers={"content-type": "text/plain"},
            body_iterator=error_iterator,
        )

        with patch.object(
            service,
            "_validate_endpoint",
            return_value={"agent_id": 7, "tenant_id": "agent-tenant", "version": "1", "is_enabled": True},
        ), patch.object(
            service.adapter,
            "parse_a2a_message",
            return_value={"message": {"parts": []}},
        ), patch.object(
            service,
            "_resolve_task_id",
            return_value=("task-1", "ctx-1", True),
        ), patch.object(service, "_store_user_message"), patch.object(
            service,
            "_store_error_response",
        ) as store_error, patch.object(
            service.adapter,
            "build_agent_request",
            return_value={"agent_id": 7, "query": "hello", "history": [], "is_debug": True},
        ), patch.object(
            service.adapter,
            "build_a2a_task_event",
            side_effect=lambda **kwargs: kwargs,
        ), patch(
            "management.services.agent.a2a.service.forward_a2a_run",
            new_callable=AsyncMock,
            return_value=stream_response,
        ):
            result = [
                event
                async for event in service.handle_message_stream(
                    "endpoint-1",
                    {"message": {}},
                    user_id="caller-user",
                )
            ]

        assert len(result) == 2
        assert result[0]["task"]["status"]["state"] == "TASK_STATE_WORKING"
        assert result[1]["data"]["status"]["state"] == "TASK_STATE_FAILED"
        store_error.assert_called_once_with(
            "task-1",
            "Runtime service returned HTTP 502",
            "endpoint-1",
        )
        assert error_iterator.closed is True

    @pytest.mark.asyncio
    async def test_handle_message_stream_closes_runtime_stream_when_consumer_disconnects(self):
        """Closing the A2A generator releases the proxied runtime stream immediately."""
        from management.services.agent.a2a.service import A2AServerService

        service = A2AServerService()
        body_iterator = AsyncMockIterator([
            'data: {"type": "final_answer", "content": "partial"}',
            'data: {"type": "final_answer", "content": "unread"}',
        ])
        stream_response = MagicMock(
            status_code=200,
            headers={},
            body_iterator=body_iterator,
        )

        with patch.object(
            service,
            "_validate_endpoint",
            return_value={"agent_id": 7, "tenant_id": "agent-tenant", "version": "1", "is_enabled": True},
        ), patch.object(
            service.adapter,
            "parse_a2a_message",
            return_value={"message": {"parts": []}},
        ), patch.object(
            service,
            "_resolve_task_id",
            return_value=("task-1", "ctx-1", True),
        ), patch.object(service, "_store_user_message"), patch.object(
            service,
            "_store_agent_response",
        ) as store_response, patch.object(
            service.adapter,
            "build_agent_request",
            return_value={"agent_id": 7, "query": "hello", "history": [], "is_debug": True},
        ), patch.object(
            service.adapter,
            "build_a2a_task_event",
            side_effect=lambda **kwargs: kwargs,
        ), patch(
            "management.services.agent.a2a.service.forward_a2a_run",
            new_callable=AsyncMock,
            return_value=stream_response,
        ):
            stream = service.handle_message_stream(
                "endpoint-1",
                {"message": {}},
                user_id="caller-user",
            )
            assert (await anext(stream))["task"]["status"]["state"] == "TASK_STATE_WORKING"
            assert (await anext(stream))["artifactUpdate"]["artifact"]["parts"] == [{"text": "partial"}]
            await stream.aclose()

        assert body_iterator.closed is True
        store_response.assert_not_called()


class TestHandleMessageSendValidation:
    """Test class for handle_message_send validation."""

    @pytest.mark.asyncio
    async def test_handle_message_send_endpoint_not_found(self):
        """Test handle_message_send when endpoint not found."""
        from management.services.agent.a2a.service import (
            A2AServerService,
            EndpointNotFoundError
        )

        service = A2AServerService()

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.get_server_agent_by_endpoint.return_value = None

            with pytest.raises(EndpointNotFoundError):
                await service.handle_message_send(
                    endpoint_id="nonexistent",
                    message={"message": {"parts": []}}
                )

    @pytest.mark.asyncio
    async def test_handle_message_send_agent_disabled(self):
        """Test handle_message_send when agent is disabled."""
        from management.services.agent.a2a.service import (
            A2AServerService,
            AgentNotEnabledError
        )

        service = A2AServerService()

        mock_server_agent = {
            "endpoint_id": "test-endpoint",
            "agent_id": 1,
            "is_enabled": False
        }

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.get_server_agent_by_endpoint.return_value = mock_server_agent

            with pytest.raises(AgentNotEnabledError):
                await service.handle_message_send(
                    endpoint_id="test-endpoint",
                    message={"message": {"parts": []}}
                )


class TestHandleMessageStreamValidation:
    """Test class for handle_message_stream validation."""

    @pytest.mark.asyncio
    async def test_handle_message_stream_endpoint_not_found(self):
        """Test handle_message_stream when endpoint not found."""
        from management.services.agent.a2a.service import (
            A2AServerService,
            EndpointNotFoundError
        )

        service = A2AServerService()

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.get_server_agent_by_endpoint.return_value = None

            with pytest.raises(EndpointNotFoundError):
                events = []
                async for event in service.handle_message_stream(
                    endpoint_id="nonexistent",
                    message={"message": {"parts": []}}
                ):
                    events.append(event)

    @pytest.mark.asyncio
    async def test_handle_message_stream_agent_disabled(self):
        """Test handle_message_stream when agent is disabled."""
        from management.services.agent.a2a.service import (
            A2AServerService,
            AgentNotEnabledError
        )

        service = A2AServerService()

        mock_server_agent = {
            "endpoint_id": "test-endpoint",
            "agent_id": 1,
            "is_enabled": False
        }

        with patch("management.services.agent.a2a.service.a2a_agent_db") as mock_db:
            mock_db.get_server_agent_by_endpoint.return_value = mock_server_agent

            with pytest.raises(AgentNotEnabledError):
                events = []
                async for event in service.handle_message_stream(
                    endpoint_id="test-endpoint",
                    message={"message": {"parts": []}}
                ):
                    events.append(event)


class TestHelperFunctions:
    """Test class for helper functions."""

    def test_generate_task_id(self):
        """Test _generate_task_id produces valid IDs."""
        from management.services.agent.a2a.service import _generate_task_id

        task_id = _generate_task_id()

        assert task_id.startswith("task_")
        assert len(task_id) > 5

    def test_generate_task_id_unique(self):
        """Test _generate_task_id produces unique IDs."""
        from management.services.agent.a2a.service import _generate_task_id

        ids = set()
        for _ in range(100):
            ids.add(_generate_task_id())

        assert len(ids) == 100

    def test_generate_endpoint_id(self):
        """Test _generate_endpoint_id produces valid IDs."""
        from management.services.agent.a2a.service import _generate_endpoint_id

        endpoint_id = _generate_endpoint_id(agent_id=123)

        assert endpoint_id.startswith("a2a_123_")
        assert len(endpoint_id) > 10

    def test_generate_endpoint_id_unique(self):
        """Test _generate_endpoint_id produces unique IDs."""
        from management.services.agent.a2a.service import _generate_endpoint_id

        ids = set()
        for _ in range(100):
            ids.add(_generate_endpoint_id(agent_id=1))

        assert len(ids) == 100


# Helper class for async iterator mock
class AsyncMockIterator:
    """Helper class to create async iterator from a list."""

    def __init__(self, items):
        self.items = items
        self.index = 0
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.index >= len(self.items):
            raise StopAsyncIteration
        item = self.items[self.index]
        self.index += 1
        return item

    async def aclose(self):
        self.closed = True
