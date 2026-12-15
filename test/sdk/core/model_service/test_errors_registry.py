# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Safe error and explicit registration boundaries, without actual provider calls."""

import json

import pytest
from nexent.core.model_service.adapters.openai_chat import (
    ModelAdapterError,
    OpenAIChatAdapter,
)
from nexent.core.model_service.contracts import ModelError
from nexent.core.model_service.errors import normalize_model_error
from nexent.core.model_service.http_contracts import (
    ModelTransportError,
    RawHttpResponse,
)
from pydantic import ValidationError


@pytest.fixture
def openai_profile(protocol_profile):
    return protocol_profile


@pytest.mark.parametrize(
    "status,code,expected,retryable",
    [
        (429, "insufficient_quota", "MODEL_QUOTA_EXHAUSTED", False),
        (400, "context_length_exceeded", "MODEL_CONTEXT_EXCEEDED", False),
        (200, "invalid_api_key", "MODEL_AUTHENTICATION_ERROR", False),
        (200, "rate_limit_exceeded", "MODEL_RATE_LIMITED", True),
        (401, "rate_limit_exceeded", "MODEL_AUTHENTICATION_ERROR", False),
        (404, "rate_limit_exceeded", "MODEL_NOT_FOUND", False),
        (200, "model_not_found", "MODEL_NOT_FOUND", False),
    ],
)
def test_only_known_provider_codes_affect_control_and_auth_status_never_retries(
    status, code, expected, retryable
):
    raw = RawHttpResponse(
        status,
        {},
        json.dumps({"error": {"code": code, "message": "dummy-private"}}).encode(),
    )
    public = normalize_model_error(
        ModelTransportError("HTTP_STATUS_ERROR", response=raw),
        request_id="r1",
        max_attempts=3,
        will_retry=True,
    )
    assert public.category == expected and public.retryable is retryable
    assert public.provider_code == code
    assert "dummy-private" not in public.safe_message
    assert public.message_source == "system"


@pytest.mark.parametrize(
    "body",
    [
        b'{"error":{"code":"dummy-private","message":"dummy-private"}}',
        b'{"error":{"code":2}}',
        b'{"error":false}',
        b"\xff",
        b"{broken",
    ],
)
def test_unknown_or_malformed_provider_body_keeps_safe_status_classification(body):
    public = normalize_model_error(
        ModelTransportError(
            "HTTP_STATUS_ERROR", response=RawHttpResponse(500, {}, body)
        ),
        request_id="r1",
    )
    assert public.category == "MODEL_SERVICE_UNAVAILABLE"
    assert public.provider_code is None
    assert public.safe_message.startswith("(500) ")


@pytest.mark.parametrize(
    "status,code,message,category",
    [
        (400, "InvalidParameter", "Input exceeds the context limit (1048568 tokens). Please shorten the input.",
         "MODEL_CONTEXT_EXCEEDED"),
        (400, "InvalidParameter", "Invalid temperature. Please shorten the input.", "MODEL_REQUEST_INVALID"),
        (400, "other", "Input exceeds the context limit (1048568 tokens). Please shorten the input.",
         "MODEL_REQUEST_INVALID"),
        (401, "InvalidParameter", "Input exceeds the context limit (1048568 tokens). Please shorten the input.",
         "MODEL_AUTHENTICATION_ERROR"),
        (400, None, "number of input tokens (41291) has exceeded max_seq_len (32768) limit.",
         "MODEL_CONTEXT_EXCEEDED"),
        (400, "invalid_request_error", "number of input tokens (41291) has exceeded max_seq_len (32768) limit.",
         "MODEL_CONTEXT_EXCEEDED"),
        (400, None, "number of input tokens (32768) has exceeded max_seq_len (32768) limit.",
         "MODEL_REQUEST_INVALID"),
        (400, None, "number of output tokens (41291) has exceeded max_seq_len (32768) limit.",
         "MODEL_REQUEST_INVALID"),
        (400, None, "Invalid setting: number of input tokens (41291) has exceeded max_seq_len (32768) limit.",
         "MODEL_REQUEST_INVALID"),
        (401, None, "number of input tokens (41291) has exceeded max_seq_len (32768) limit.",
         "MODEL_AUTHENTICATION_ERROR"),
    ],
)
def test_context_overflow_alias_requires_exact_provider_response_shape(status, code, message, category):
    response = RawHttpResponse(status, {}, json.dumps({"error": {"code": code, "message": message}}).encode())

    error = normalize_model_error(ModelTransportError("HTTP_STATUS_ERROR", response=response), request_id="r1")

    assert error.category == category
    assert not error.retryable


def test_unknown_exception_and_protocol_text_are_not_public_diagnostics():
    for error in [ValueError("dummy-private"), ModelAdapterError("dummy-private")]:
        public = normalize_model_error(error, request_id="r1")
        assert public.category == "MODEL_PROTOCOL_ERROR"
        assert "dummy-private" not in str(public.model_dump())


def test_attempt_invariants_do_not_allow_impossible_retry_claims():
    values = {
        "category": "MODEL_TIMEOUT",
        "scope": "transport",
        "retryable": True,
        "will_retry": True,
        "attempt": 1,
        "max_attempts": 3,
        "safe_message": "Request timed out.",
        "request_id": "r1",
    }
    for update in [{"attempt": 4}, {"attempt": 3}, {"retryable": False}]:
        with pytest.raises(ValidationError):
            ModelError(**(values | update))


def test_adapter_error_normalization_uses_the_shared_safe_contract():
    public = OpenAIChatAdapter().normalize_error(
        ModelTransportError("HTTP_TIMEOUT"),
        request_id="r1",
        attempt=1,
        max_attempts=3,
        will_retry=True,
    )
    assert public.category == "MODEL_TIMEOUT" and public.will_retry


def test_success_status_error_envelopes_are_not_completed_messages(openai_profile):
    from nexent.core.model_service.adapters.openai_stream import OpenAIStreamDecoder
    from nexent.core.model_service.contracts import ModelMessage, ModelRequest
    from nexent.core.model_service.sse import SSEEvent

    req = ModelRequest(
        request_id="r1",
        outlet_id=openai_profile.outlet_id,
        config_revision=openai_profile.config_revision,
        messages=[ModelMessage(semantic_role="user")],
        stream=True,
    )
    body = b'{"error":{"code":"insufficient_quota","message":"dummy-private"}}'
    raw = RawHttpResponse(200, {}, body)
    for decode in [
        lambda: OpenAIChatAdapter().decode_response(raw, req, openai_profile),
        lambda: OpenAIStreamDecoder(req, openai_profile).push(SSEEvent(body.decode())),
    ]:
        with pytest.raises(ModelAdapterError, match="^MODEL_PROVIDER_ERROR$") as caught:
            decode()
        error = normalize_model_error(
            caught.value, request_id="r1", max_attempts=3, will_retry=True
        )
        assert error.category == "MODEL_QUOTA_EXHAUSTED" and not error.will_retry
        assert "dummy-private" not in repr(caught.value)
        assert error.message_source == "system"
        assert "dummy-private" not in error.safe_message


@pytest.mark.parametrize("body,expected", [
    (b'{"detail":"top_p must be 0.95"}', "top_p must be 0.95"),
    (b'{"detail":[{"msg":"field is required"}]}', "field is required"),
    (b'gateway failed', "gateway failed"),
    (b'', "The model service is temporarily unavailable."),
])
def test_http_detail_shapes_and_empty_body_keep_status(body, expected):
    error = normalize_model_error(ModelTransportError("HTTP_STATUS_ERROR", response=RawHttpResponse(500, {}, body)), request_id="r1")
    assert error.safe_message == "(500) " + expected


@pytest.mark.parametrize("code", ["MODEL_STREAM_AFTER_FINISH", "MODEL_STREAM_FINISH_CONFLICT",
    "MODEL_RESPONSE_INVALID", "HTTP_STREAM_FORMAT_INVALID", "MODEL_USAGE_CONFLICT"])
def test_known_diagnostic_messages_are_bilingual_and_not_raw(code):
    from nexent.core.model_service.errors import model_error_message

    error = normalize_model_error(ModelAdapterError(code), request_id="r1")
    assert error.diagnostic_code == code
    assert error.message_source == "system"
    assert model_error_message(error, "zh-CN") != model_error_message(error, "en")
    assert "模型服务原始错误" not in model_error_message(error, "zh")
    assert code not in model_error_message(error, "zh")


def test_unknown_provider_diagnostic_keeps_source_label_and_known_code_hides_vendor_text():
    from nexent.core.model_service.errors import model_error_message

    response = RawHttpResponse(400, {}, b'{"error":{"message":"unsupported custom setting","param":"top_p"}}')
    error = normalize_model_error(ModelTransportError("HTTP_STATUS_ERROR", response=response), request_id="r1")
    assert model_error_message(error, "zh") == "模型服务原始错误：(400) unsupported custom setting"
    assert model_error_message(error, "en") == "Original model service error: (400) unsupported custom setting"
    known = RawHttpResponse(401, {}, b'{"error":{"code":"invalid_api_key","message":"vendor-only wording"}}')
    error = normalize_model_error(ModelTransportError("HTTP_STATUS_ERROR", response=known), request_id="r2")
    assert error.message_source == "system"
    assert "vendor-only" not in model_error_message(error, "zh")
    assert "认证失败" in model_error_message(error, "zh")
    assert "(401)" in model_error_message(error, "en")
