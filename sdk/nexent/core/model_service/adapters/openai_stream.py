# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""One-message OpenAI-compatible stream state, independent of HTTP execution."""

import json
from uuid import uuid4

from nexent.core.model_service.adapters.openai_chat import (
    ModelAdapterError,
    OpenAIChatAdapter,
    _usage,
    parse_json,
    record_openai_usage,
)
from nexent.core.model_service.contracts import ModelEvent, ModelRequest, ToolCallDelta
from nexent.core.model_service.http_contracts import RawHttpResponse
from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile
from nexent.core.model_service.sse import SSEEvent
from nexent.monitor.first_token import has_reasoning_output


class OpenAIStreamDecoder:
    """Accumulate complete calls only after a declared provider completion boundary."""

    def __init__(
        self,
        request: ModelRequest,
        profile: ResolvedModelProfile,
        *,
        require_done: bool = False,
        max_message_bytes: int = 32 * 1024 * 1024,
        max_tool_calls: int = 128,
    ):
        if type(require_done) is not bool or any(
            type(value) is not int or value <= 0 for value in (max_message_bytes, max_tool_calls)
        ):
            raise ValueError("Invalid model stream limits or completion declaration")
        if not request.stream:
            raise ModelAdapterError("MODEL_STREAM_REQUEST_REQUIRED")
        self._request, self._profile = request, profile
        self._require_done = require_done
        self._limit, self._tool_limit, self._size = max_message_bytes, max_tool_calls, 0
        self._message_id = uuid4()
        self._sequence = 0
        self._closed = False
        self._finish = None
        self._finish_details = None
        self._identity = {}
        self._content, self._reasoning, self._refusal = [], [], []
        self._calls = {}
        self._usage_raw = None
        self._usage_diagnostic = {}
        self._unknown = []

    def _fail(self, category):
        self._closed = True
        raise ModelAdapterError(category)

    def _event(self, kind, **payload):
        self._sequence += 1
        return ModelEvent(
            request_id=self._request.request_id,
            message_id=self._message_id,
            sequence=self._sequence,
            type=kind,
            **payload,
        )

    def _update_usage(self, raw):
        # Each frame reports a cumulative snapshot, not an increment.
        if self._usage_diagnostic:
            return
        try:
            _usage(raw, self._profile.capabilities.usage.semantics_id)
        except ModelAdapterError as error:
            self._usage_diagnostic["usage_diagnostic"] = error.category
            self._usage_raw = None
            return
        merged = dict(self._usage_raw or {})
        for key, value in raw.items():
            if value is None:
                continue
            if key in {"prompt_tokens_details", "completion_tokens_details"}:
                value = {**merged.get(key, {}), **{k: v for k, v in value.items() if v is not None}}
            merged[key] = value
        self._usage_raw = merged

    def _complete(self):
        if self._finish is None:
            self._fail("MODEL_RESPONSE_INCOMPLETE")
        ordered = sorted(self._calls.items())
        message = {
            "role": "assistant",
            "content": "".join(self._content) if self._content else None,
            "reasoning_content": "".join(self._reasoning) if self._reasoning else None,
            "refusal": "".join(self._refusal) if self._refusal else None,
            "tool_calls": [
                {
                    "id": call["id"],
                    "type": "function",
                    "function": {"name": "".join(call["name"]), "arguments": "".join(call["arguments"])},
                }
                for _, call in ordered
            ],
        }
        if self._finish == "tool_calls" and not ordered:
            self._fail("MODEL_TOOL_CALL_INVALID")
        body = {
            **self._identity,
            "choices": [{"index": 0, "message": message, "finish_reason": self._finish,
                         "finish_details": self._finish_details}],
            "usage": self._usage_raw,
        }
        raw = RawHttpResponse(200, {}, json.dumps(body, ensure_ascii=False).encode())
        complete = OpenAIChatAdapter().decode_response(raw, self._request, self._profile)
        calls = [
            call.model_copy(update={"index": index, "local_call_id": state["local_id"]})
            for call, (index, state) in zip(complete.tool_calls, ordered)
        ]
        complete = complete.model_copy(
            update={
                "message_id": self._message_id,
                "tool_calls": calls,
                "provider_metadata": {
                    **complete.provider_metadata,
                    **self._usage_diagnostic,
                    "unmapped_delta_fields": self._unknown,
                },
            }
        )
        self._closed = True
        # Emit one final snapshot so legacy consumers cannot sum cumulative frames.
        events = [self._event("usage", usage=complete.usage)] if self._usage_raw is not None else []
        return events + [self._event("message_completed", message=complete, finish_reason=complete.finish_reason)]

    def push(self, frame: SSEEvent) -> list[ModelEvent]:
        if self._closed:
            raise ModelAdapterError("MODEL_STREAM_CLOSED")
        try:
            self._size += len(frame.data.encode("utf-8"))
            if self._size > self._limit:
                self._fail("MODEL_RESPONSE_TOO_LARGE")
            if frame.data == "[DONE]":
                return self._complete()
            body = parse_json(frame.data)
            if isinstance(body, dict) and isinstance(body.get("usage"), dict):
                self._update_usage(body["usage"])
                record_openai_usage(self._usage_raw or body["usage"], self._profile)
            if isinstance(body, dict) and body.get("error") is not None:
                raise ModelAdapterError(
                    "MODEL_PROVIDER_ERROR", response=RawHttpResponse(200, {}, frame.data.encode("utf-8"), frame.sensitive_values)
                )
            if not isinstance(body, dict) or not isinstance(body.get("choices"), list):
                self._fail("MODEL_RESPONSE_INVALID")
            for key in ("id", "model"):
                if key in body:
                    value = body[key]
                    if (
                        not isinstance(value, str)
                        or not value.strip()
                        or key in self._identity
                        and self._identity[key] != value
                    ):
                        self._fail("MODEL_STREAM_IDENTITY_CONFLICT")
                    self._identity[key] = value
            events = []
            if body.get("usage") is not None and not isinstance(body["usage"], dict):
                self._update_usage(body["usage"])
            choices = body["choices"]
            if not choices:
                if body.get("usage") is None:
                    self._fail("MODEL_RESPONSE_INVALID")
                return events
            if len(choices) != 1:
                self._fail("MODEL_RESPONSE_INVALID")
            choice = choices[0]
            if not isinstance(choice, dict) or type(choice.get("index")) is not int or choice["index"] != 0:
                self._fail("MODEL_RESPONSE_INVALID")
            delta = choice.get("delta")
            if not isinstance(delta, dict) or delta.get("role", "assistant") != "assistant":
                self._fail("MODEL_RESPONSE_INVALID")
            if self._finish is not None:
                # A generation boundary can precede an empty usage/metadata trailer.
                for key in ("content", "reasoning_content", "refusal"):
                    value = delta.get(key)
                    if value is not None and not isinstance(value, str):
                        self._fail("MODEL_RESPONSE_INVALID")
                calls = delta.get("tool_calls")
                if calls is not None and not isinstance(calls, list):
                    self._fail("MODEL_TOOL_CALL_INVALID")
                if any(delta.get(key) for key in ("content", "reasoning_content", "refusal", "tool_calls")):
                    self._fail("MODEL_STREAM_AFTER_FINISH")
                finish = choice.get("finish_reason")
                if finish is not None:
                    if not isinstance(finish, str) or not finish.strip():
                        self._fail("MODEL_RESPONSE_INVALID")
                    if finish != self._finish:
                        self._fail("MODEL_STREAM_FINISH_CONFLICT")
                return events
            for key, target, kind in (
                ("reasoning_content", self._reasoning, "reasoning_delta"),
                ("content", self._content, "text_delta"),
                ("refusal", self._refusal, "text_delta"),
            ):
                value = delta.get(key)
                if value is None:
                    continue
                if not isinstance(value, str):
                    self._fail("MODEL_RESPONSE_INVALID")
                if value:
                    target.append(value)
                    payload = {"delta": value}
                    if kind == "text_delta":
                        payload["content_kind"] = "refusal" if key == "refusal" else "text"
                    events.append(self._event(kind, **payload))
            raw_calls = delta.get("tool_calls")
            if raw_calls is not None:
                if not isinstance(raw_calls, list):
                    self._fail("MODEL_TOOL_CALL_INVALID")
                for raw_call in raw_calls:
                    events.append(self._call_delta(raw_call))
            unknown = {
                key: value
                for key, value in delta.items()
                if key not in {"role", "content", "reasoning_content", "refusal", "tool_calls"}
            }
            if unknown:
                self._unknown.append(unknown)
            finish = choice.get("finish_reason")
            if finish is not None:
                if not isinstance(finish, str) or not finish.strip():
                    self._fail("MODEL_RESPONSE_INVALID")
                self._finish = finish
                self._finish_details = choice.get("finish_details")
            # Do not promote provider-specific fields to visible output or change retry eligibility.
            observe = self._request._on_stream_output
            if unknown and observe is not None and has_reasoning_output(unknown):
                if not (delta.get("content") or delta.get("reasoning_content") or delta.get("refusal")):
                    observe("reasoning")
            return events
        except ModelAdapterError:
            self._closed = True
            raise
        except (ValueError, TypeError, UnicodeError, RecursionError):
            self._fail("MODEL_RESPONSE_INVALID")

    def _call_delta(self, raw):
        if not isinstance(raw, dict) or type(raw.get("index")) is not int or raw["index"] < 0:
            self._fail("MODEL_TOOL_CALL_INVALID")
        index = raw["index"]
        if index not in self._calls:
            if len(self._calls) >= self._tool_limit:
                self._fail("MODEL_TOOL_CALL_LIMIT")
            self._calls[index] = {"local_id": uuid4(), "id": None, "name": [], "arguments": []}
        state = self._calls[index]
        kind = raw.get("type", "function")
        # SiliconFlow uses a null type on argument fragments after binding the call.
        if kind != "function" and not (kind is None and state["id"] is not None):
            self._fail("MODEL_TOOL_CALL_INVALID")
        value = raw.get("id")
        # Some providers repeat an empty placeholder after establishing the call identity.
        if value == "" and state["id"] is not None:
            value = None
        if value is not None:
            if not isinstance(value, str) or not value.strip() or state["id"] is not None and state["id"] != value:
                self._fail("MODEL_STREAM_IDENTITY_CONFLICT")
            state["id"] = value
        function = raw.get("function", {})
        if not isinstance(function, dict):
            self._fail("MODEL_TOOL_CALL_INVALID")
        for key in ("name", "arguments"):
            if key in function:
                if not isinstance(function[key], str):
                    self._fail("MODEL_TOOL_CALL_INVALID")
                state[key].append(function[key])
        return self._event(
            "tool_call_delta",
            tool_call_delta=ToolCallDelta(
                local_call_id=state["local_id"],
                index=index,
                provider_call_id=state["id"],
                name_delta=function.get("name"),
                arguments_delta=function.get("arguments"),
            ),
        )

    def finish(self) -> list[ModelEvent]:
        if self._closed:
            return []
        if self._require_done:
            self._fail("MODEL_RESPONSE_INCOMPLETE")
        try:
            return self._complete()
        except ModelAdapterError:
            self._closed = True
            raise
