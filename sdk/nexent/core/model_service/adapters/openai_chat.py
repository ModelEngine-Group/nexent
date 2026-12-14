# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""OpenAI-compatible chat framing; runtime execution and retries stay outside."""

import json
import math

from pydantic import ValidationError

from nexent.core.model_service.contracts import AssistantMessage, ModelRequest, TokenUsage, ToolCall
from nexent.core.model_service.http_contracts import PreparedHttpRequest, RawHttpResponse
from nexent.core.model_service.parameter_transforms import parameter_transform_references, transform_parameter
from nexent.core.model_service.profiles.contracts import VersionedReference
from nexent.core.model_service.profiles.instruction_mapping import validate_instruction_mapping
from nexent.core.model_service.profiles.parameter_bindings import validate_parameter_bindings
from nexent.core.model_service.profiles.parameter_rules import compile_parameter_rules, validate_saved_parameter_values
from nexent.core.model_service.profiles.parameter_schema import ParameterValidationError, validate_sampling_parameters
from nexent.core.model_service.profiles.request_parameters import (
    THINKING_API_PATHS, THINKING_DEGREE_PATHS, THINKING_SWITCH_PATHS, _set, _tokens, apply_extra_api_parameters,
)
from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile
from nexent.core.models.message_utils import merge_system_messages
from nexent.core.models.sampling import without_unset_sampling


class ModelAdapterError(ValueError):
    """Fixed protocol category without model text, tool arguments or raw body."""

    def __init__(self, category: str, *, response: RawHttpResponse | None = None):
        self.category = category
        self.response = response
        super().__init__(category)


class _DuplicateJSONMember(ValueError):
    pass


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJSONMember("Duplicate JSON member")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("Invalid JSON constant")


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Invalid JSON number")
    return number


_THINKING_KEYS = {"enable_thinking", "reasoning_effort", "reasoning_budget_tokens"}


def _legacy_thinking_switches(body):
    switches = {}
    for path in THINKING_SWITCH_PATHS:
        value = body
        for part in _tokens(path):
            if not isinstance(value, dict) or part not in value:
                break
            value = value[part]
        else:
            switches[path] = value
    return switches


def _remove_wire_path(body, tokens):
    key, *rest = tokens
    if not rest:
        body.pop(key, None)
    elif isinstance(child := body.get(key), dict):
        _remove_wire_path(child, rest)
        if not child:
            body.pop(key)


def parse_json(text: str):
    return json.loads(
        text, object_pairs_hook=_unique_object, parse_constant=_invalid_constant, parse_float=_finite_float
    )


def _content_parts(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [{"type": "text", "text": value}]
    if isinstance(value, list) and all(isinstance(part, dict) and isinstance(part.get("type"), str) for part in value):
        return value
    raise ModelAdapterError("MODEL_RESPONSE_INVALID")


def _usage(raw, semantics_id):
    if raw is None:
        return TokenUsage(semantics_id=semantics_id)
    if not isinstance(raw, dict):
        raise ModelAdapterError("MODEL_USAGE_INVALID")
    details = []
    for key in ("prompt_tokens_details", "completion_tokens_details"):
        value = raw.get(key)
        if value is None:
            value = {}
        if not isinstance(value, dict):
            raise ModelAdapterError("MODEL_USAGE_INVALID")
        details.append(value)
    try:
        return TokenUsage(
            input_tokens=raw.get("prompt_tokens"),
            output_tokens=raw.get("completion_tokens"),
            total_tokens=raw.get("total_tokens"),
            cached_input_tokens=details[0].get("cached_tokens"),
            reasoning_tokens=details[1].get("reasoning_tokens"),
            origin="provider",
            semantics_id=semantics_id,
        )
    except ValidationError:
        raise ModelAdapterError("MODEL_USAGE_INVALID") from None


def _tool_call(raw, index):
    if not isinstance(raw, dict) or raw.get("type") != "function" or not isinstance(raw.get("function"), dict):
        raise ModelAdapterError("MODEL_TOOL_CALL_INVALID")
    function = raw["function"]
    arguments = function.get("arguments")
    if not isinstance(arguments, str):
        raise ModelAdapterError("MODEL_TOOL_CALL_INVALID")
    json_arguments = arguments
    trimmed_arguments = arguments.rstrip(" \t\r\n")
    if trimmed_arguments.endswith("</tool_call>"):
        json_arguments = trimmed_arguments.removesuffix("</tool_call>")
    parsed, diagnostic = None, None
    try:
        parsed = parse_json(json_arguments)
    except _DuplicateJSONMember:
        diagnostic = "arguments_duplicate_key"
    except (ValueError, RecursionError):
        diagnostic = "arguments_invalid_json"
    else:
        if not isinstance(parsed, dict):
            parsed, diagnostic = None, "arguments_not_object"
        else:
            arguments = json_arguments
    try:
        return ToolCall(
            provider_call_id=raw.get("id"),
            index=index,
            name=function.get("name"),
            raw_arguments=arguments,
            parsed_arguments=parsed,
            argument_error="INVALID_TOOL_ARGUMENTS" if diagnostic else None,
            argument_diagnostic=diagnostic,
        )
    except ValidationError:
        raise ModelAdapterError("MODEL_TOOL_CALL_INVALID") from None


def record_openai_usage(raw, profile):
    from nexent.core.model_service.turn_usage import record_chat_usage

    record_chat_usage(raw, input_includes_cache=profile.capabilities.usage.input_includes_cached != "unsupported")


class OpenAIChatAdapter:
    """Single-choice messages with declared parameter bindings and wire metadata."""

    reference = VersionedReference(ref="openai_chat_v1", version=1)
    protocol_reference = VersionedReference(ref="openai_chat_completions", version=1)

    def __init__(self, *, reasoning_replay: bool = False):
        if type(reasoning_replay) is not bool:
            raise ValueError("Reasoning replay declaration must be boolean")
        self._reasoning_replay = reasoning_replay

    def prepare_http_request(self, request: ModelRequest, profile: ResolvedModelProfile) -> PreparedHttpRequest:
        if request.outlet_id != profile.outlet_id or request.config_revision != profile.config_revision:
            raise ModelAdapterError("MODEL_SNAPSHOT_MISMATCH")
        if profile.bindings.protocol != self.protocol_reference:
            raise ModelAdapterError("MODEL_PROTOCOL_UNSUPPORTED")
        validate_instruction_mapping(profile.instruction_mapping)
        if request.tools and profile.capabilities.tools.status != "supported":
            raise ModelAdapterError("NATIVE_TOOL_PROTOCOL_UNAVAILABLE")
        mappings = profile.instruction_mapping.mappings.model_dump()
        system_messages = []
        messages = []
        for message in request.messages:
            role = mappings.get(message.semantic_role, message.semantic_role)
            if role not in profile.instruction_mapping.supported_roles:
                raise ModelAdapterError("MODEL_ROLE_UNSUPPORTED")
            if message.tool_calls and role != "assistant" or message.tool_call_id is not None and role != "tool":
                raise ModelAdapterError("MODEL_MESSAGE_INVALID")
            if role == "tool" and message.tool_call_id is None:
                raise ModelAdapterError("MODEL_MESSAGE_INVALID")
            if (
                message.tool_calls or message.tool_call_id is not None or role == "tool"
            ) and profile.capabilities.tools.status != "supported":
                raise ModelAdapterError("NATIVE_TOOL_PROTOCOL_UNAVAILABLE")
            parts = message.content_parts
            if any(
                part.get("type")
                not in {"text", "image_url", "input_audio", "audio_url", "video_url", "input_image", "input_video"}
                for part in parts
            ):
                raise ModelAdapterError("MODEL_CONTENT_UNSUPPORTED")
            if any(part.get("type") == "text" and not isinstance(part.get("text"), str) for part in parts):
                raise ModelAdapterError("MODEL_CONTENT_UNSUPPORTED")
            simple_text = len(parts) == 1 and set(parts[0]) == {"type", "text"}
            wire = {"role": role, "content": parts[0]["text"] if simple_text else parts}
            if not parts:
                wire["content"] = None if role == "assistant" and message.tool_calls else ""
            if message.tool_call_id is not None:
                wire["tool_call_id"] = message.tool_call_id
            if message.tool_calls:
                wire["tool_calls"] = [
                    {
                        "id": call.provider_call_id,
                        "type": "function",
                        "function": {"name": call.name, "arguments": call.raw_arguments},
                    }
                    for call in message.tool_calls
                ]
            if message.reasoning_parts:
                if (
                    not self._reasoning_replay
                    or role != "assistant"
                    or any(
                        part.get("type") != "text" or not isinstance(part.get("text"), str)
                        for part in message.reasoning_parts
                    )
                ):
                    raise ModelAdapterError("MODEL_REASONING_FORMAT_UNSUPPORTED")
                wire["reasoning_content"] = "".join(part["text"] for part in message.reasoning_parts)
            (system_messages if role == "system" else messages).append(wire)
        if len(system_messages) > 1:
            system_messages = merge_system_messages(system_messages)
        body = {
            "model": profile.identity.request_model_id,
            "messages": system_messages + messages,
            "stream": request.stream,
        }
        if request.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {"name": tool.name, "description": tool.description, "parameters": tool.input_schema},
                }
                for tool in request.tools
            ]
        if request.stream:
            body["stream_options"] = {"include_usage": True}
        try:
            rules = compile_parameter_rules(profile.parameter_rules)
            validate_saved_parameter_values(rules, profile.parameter_values)
            bindings = validate_parameter_bindings(rules, parameter_transform_references())
            values = profile.parameter_values
            toggle = values.get("enable_thinking")
            has_toggle = "enable_thinking" in bindings and type(toggle) is bool
            can_disable = profile.capabilities.reasoning.can_disable is not False
            effort_off = (
                not has_toggle and "reasoning_effort" in bindings and values.get("reasoning_effort") == "none"
            )
            thinking_off = can_disable and ((has_toggle and toggle is False) or effort_off)
            off_key = "reasoning_effort" if effort_off else "enable_thinking"
            allow_legacy_switch = can_disable and not has_toggle and not thinking_off
            omitted = {"max_tokens", "max_completion_tokens", "max_output_tokens"}
            if request.purpose == "history_summary":
                omitted.update({"tools", "tool_choice", "parallel_tool_calls", "functions", "function_call"})
            if request.purpose == "text_continuation":
                omitted.update({"tools", "tool_choice", "parallel_tool_calls", "response_format", "stop"})
            for key, binding in bindings.items():
                if key in omitted or binding["path"].split("/")[1] in omitted:
                    continue
                if key in _THINKING_KEYS and (values.get(key) is None or (thinking_off and key != off_key)):
                    continue
                if key == "enable_thinking" and toggle is False and not can_disable:
                    continue
                if key in {"temperature", "top_p"} and (
                    getattr(profile.capabilities.sampling, key).status == "unsupported"
                    or profile.parameter_values.get(key) is None
                ):
                    continue
                if key in profile.parameter_values:
                    _set(body, _tokens(binding["path"]), transform_parameter(binding, profile.parameter_values[key]),
                         binding["path"])
            body = apply_extra_api_parameters(
                body, [entry for entry in profile.extra_api_parameters if entry["path"].split("/")[1] not in omitted],
                # An unset binding has no wire value to supersede a legacy switch at that path.
                parameter_paths=[
                    binding["path"] for key, binding in bindings.items()
                    if not (allow_legacy_switch and key == "enable_thinking" and binding["path"] in THINKING_SWITCH_PATHS)
                ],
                ignored_thinking_paths=() if allow_legacy_switch else THINKING_API_PATHS,
            )
            if allow_legacy_switch:
                # Manual legacy switches matter only when no canonical switch controls this request.
                switches = _legacy_thinking_switches(body)
                paths = THINKING_SWITCH_PATHS if len(switches) > 1 else ()
                if any(value is False or (isinstance(value, str) and value.lower() in {"false", "disabled"})
                       for value in switches.values()):
                    paths = (*paths, *THINKING_DEGREE_PATHS, *(binding["path"] for key, binding in bindings.items()
                                                              if key in _THINKING_KEYS and key != "enable_thinking"))
                for path in paths:
                    _remove_wire_path(body, _tokens(path))
            for parameter in omitted:
                body.pop(parameter, None)
            try:
                validate_sampling_parameters(body)
            except ParameterValidationError as error:
                raise ModelAdapterError(error.category) from None
            body = without_unset_sampling(body)
            return PreparedHttpRequest(
                request_id=request.request_id,
                method=profile.connection_rules.method,
                base_url=profile.connection.base_url,
                relative_path=profile.connection_rules.relative_path,
                headers=profile.connection_rules.headers,
                credential_ref=profile.connection.credential_ref,
                json_body=body,
                timeout_seconds=profile.connection.timeout_seconds,
                ssl_verify=profile.connection.ssl_verify,
                stream_protocol="sse" if request.stream else None,
            )
        except ModelAdapterError:
            raise
        except (ParameterValidationError, ValueError, TypeError):
            raise ModelAdapterError("MODEL_REQUEST_CONFIGURATION_INVALID") from None

    def observe_error_usage(self, raw: RawHttpResponse, profile: ResolvedModelProfile) -> None:
        try:
            body = parse_json(raw.body.decode("utf-8"))
        except (ValueError, TypeError, UnicodeError, RecursionError):
            return
        if isinstance(body, dict):
            record_openai_usage(body.get("usage"), profile)

    def decode_response(
        self, raw: RawHttpResponse, request: ModelRequest, profile: ResolvedModelProfile
    ) -> AssistantMessage:
        try:
            body = parse_json(raw.body.decode("utf-8"))
            if isinstance(body, dict):
                record_openai_usage(body.get("usage"), profile)
            if isinstance(body, dict) and body.get("error") is not None:
                raise ModelAdapterError("MODEL_PROVIDER_ERROR", response=raw)
            if not isinstance(body, dict) or not isinstance(body.get("choices"), list) or len(body["choices"]) != 1:
                raise ModelAdapterError("MODEL_RESPONSE_INVALID")
            choice = body["choices"][0]
            if not isinstance(choice, dict) or type(choice.get("index")) is not int or choice["index"] != 0:
                raise ModelAdapterError("MODEL_RESPONSE_INVALID")
            message = choice.get("message")
            if not isinstance(message, dict) or message.get("role") != "assistant":
                raise ModelAdapterError("MODEL_RESPONSE_INVALID")
            finish = choice.get("finish_reason")
            if not isinstance(finish, str) or not finish.strip():
                raise ModelAdapterError("MODEL_RESPONSE_INCOMPLETE")
            calls = message.get("tool_calls")
            if calls is None:
                calls = []
            if not isinstance(calls, list):
                raise ModelAdapterError("MODEL_TOOL_CALL_INVALID")
            parts = _content_parts(message.get("content"))
            if message.get("audio") is not None:
                parts.append({"type": "audio", "audio": message["audio"]})
            usage_diagnostic = {}
            semantics_id = profile.capabilities.usage.semantics_id
            try:
                usage = _usage(body.get("usage"), semantics_id)
            except ModelAdapterError as error:
                usage = TokenUsage(semantics_id=semantics_id)
                usage_diagnostic["usage_diagnostic"] = error.category
            return AssistantMessage(
                content_parts=parts,
                reasoning_parts=_content_parts(message.get("reasoning_content")),
                refusal=message.get("refusal"),
                tool_calls=[_tool_call(call, index) for index, call in enumerate(calls)],
                finish_reason=finish,
                usage=usage,
                provider_metadata={
                    **usage_diagnostic,
                    **({"length_reason": "context_length_exceeded"}
                       if finish == "length" and isinstance(choice.get("finish_details"), dict)
                       and choice["finish_details"].get("code") == "context_length_exceeded" else {}),
                    "response_id": body.get("id"),
                    "model": body.get("model"),
                    "request_id": request.request_id,
                    "unmapped_message_fields": {
                        key: value
                        for key, value in message.items()
                        if key not in {"role", "content", "reasoning_content", "refusal", "tool_calls", "audio"}
                    },
                },
            )
        except ModelAdapterError:
            raise
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise ModelAdapterError("MODEL_RESPONSE_INVALID") from None

    def new_stream_decoder(self, request, profile):
        """Import the stream state lazily to keep complete-message helpers reusable."""
        from nexent.core.model_service.adapters.openai_stream import OpenAIStreamDecoder

        return OpenAIStreamDecoder(request, profile)

    def normalize_error(self, error, *, request_id, attempt=1, max_attempts=1, will_retry=False):
        from nexent.core.model_service.errors import normalize_model_error

        return normalize_model_error(
            error, request_id=request_id, attempt=attempt, max_attempts=max_attempts, will_retry=will_retry
        )

    def decode_stream(self, raw_events, request, profile):
        """Stop at the verified completion marker; HTTP ownership is external."""
        decoder = self.new_stream_decoder(request, profile)
        for frame in raw_events:
            for event in decoder.push(frame):
                yield event
                if event.type == "message_completed":
                    return
        yield from decoder.finish()

    async def adecode_stream(self, raw_events, request, profile):
        decoder = self.new_stream_decoder(request, profile)
        async for frame in raw_events:
            for event in decoder.push(frame):
                yield event
                if event.type == "message_completed":
                    return
        for event in decoder.finish():
            yield event
