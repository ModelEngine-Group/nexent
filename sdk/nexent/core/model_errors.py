# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Typed terminal failures shared by model adapters and Agent boundaries.

This module deliberately lives outside ``core.models`` so Agent modules can
depend on the error contract without importing every model implementation.
"""

from __future__ import annotations

import re
from enum import Enum
from http.cookies import CookieError, SimpleCookie

_COOKIE_HEADERS = {"cookie", "set-cookie"}
_CREDENTIAL_HEADERS = {"authorization", "proxy-authorization", "api-key", "x-api-key"} | _COOKIE_HEADERS
_AUTH_VALUE = re.compile(r"(?i)\b(Bearer|Basic)\s+([^\s\"'<>;,]+)")
_OPENAI_KEY = re.compile(r"\bsk-[A-Za-z0-9_*-]+")
_LABELED_SECRET = re.compile(
    r"""(?ix)
    (\b(?:x-api-key|api[-_\s]?key|(?:access|refresh)[-_\s]?token|client[-_\s]?secret|password|authorization)
    (?:\s+provided)?["']?\s*[:=]\s*)
    ("[^"\r\n]*"|'[^'\r\n]*'|(?!\[redacted\]|(?:Bearer|Basic)\s)[^\s,;&"'<>]+)
    """
)


class ModelErrorCode(str, Enum):
    """Stable error categories exposed by the Agent stream boundary."""

    RATE_LIMIT_EXHAUSTED = "model_rate_limit_exhausted"
    SERVICE_UNAVAILABLE = "model_service_unavailable"
    TIMEOUT = "model_timeout"
    CONNECTION_ERROR = "model_connection_error"
    AUTHENTICATION_ERROR = "model_authentication_error"
    NOT_FOUND = "model_not_found"
    INVALID_REQUEST = "model_invalid_request"
    CONTEXT_OVERFLOW = "model_context_overflow"
    EMPTY_RESPONSE_EXHAUSTED = "model_empty_response_exhausted"
    UNKNOWN_ERROR = "model_unknown_error"


_SAFE_ERROR_MESSAGES = {
    ModelErrorCode.RATE_LIMIT_EXHAUSTED: {
        "en": "The model is receiving too many requests. Please try again later.",
        "zh": "模型请求过于频繁，请稍后重试。",
    },
    ModelErrorCode.SERVICE_UNAVAILABLE: {
        "en": "The model service is temporarily unavailable. Please try again later.",
        "zh": "模型服务暂时不可用，请稍后重试。",
    },
    ModelErrorCode.TIMEOUT: {
        "en": "The model request timed out. Please try again later.",
        "zh": "模型请求超时，请稍后重试。",
    },
    ModelErrorCode.CONNECTION_ERROR: {
        "en": "The model service connection was interrupted. Please try again later.",
        "zh": "模型服务连接中断，请稍后重试。",
    },
    ModelErrorCode.AUTHENTICATION_ERROR: {
        "en": "The model service credentials are invalid or unauthorized.",
        "zh": "模型服务凭据无效或未获授权。",
    },
    ModelErrorCode.NOT_FOUND: {
        "en": "The selected model or model endpoint was not found.",
        "zh": "未找到所选模型或模型服务地址。",
    },
    ModelErrorCode.INVALID_REQUEST: {
        "en": "The model request is invalid and cannot be retried.",
        "zh": "模型请求无效，无法重试。",
    },
    ModelErrorCode.CONTEXT_OVERFLOW: {
        "en": "The conversation is too long for the selected model.",
        "zh": "当前会话内容超出所选模型的上下文限制。",
    },
    ModelErrorCode.EMPTY_RESPONSE_EXHAUSTED: {
        "en": "The model repeatedly returned an empty response. Please try again later.",
        "zh": "模型连续返回空响应，请稍后重试。",
    },
    ModelErrorCode.UNKNOWN_ERROR: {
        "en": "The model request failed. Please try again later.",
        "zh": "模型请求失败，请稍后重试。",
    },
}


def model_error_summary(error_code: ModelErrorCode, lang: str = "en") -> str:
    """Return the safe, predefined description for a legacy model error code."""
    messages = _SAFE_ERROR_MESSAGES[error_code]
    return messages.get(lang, messages["en"])


def _cookie_values(header: str, *, set_cookie: bool) -> set[str]:
    """Collect cookie values independently so malformed pairs do not hide later cookies."""
    # A Set-Cookie header starts with one cookie pair followed by attributes.
    pairs = [header.partition(";")[0]] if set_cookie else header.split(";")
    values = set()
    for pair in pairs:
        name, separator, value = pair.partition("=")
        value = value.strip()
        if not separator or not name.strip() or not value:
            continue

        values.add(value.strip('"'))
        if value.startswith('"') and value.endswith('"'):
            cookie = SimpleCookie()
            try:
                cookie.load(f"cookie={value}")
            except CookieError:
                continue
            if "cookie" in cookie and cookie["cookie"].value:
                values.add(cookie["cookie"].value)
    values.discard("")
    return values


def model_error_diagnostics(error: BaseException, *, client: object | None = None) -> dict[str, str | int]:
    """Keep the error message while removing known and recognizable credentials."""
    try:
        request = getattr(error, "request", None)
        if request is None:
            request = getattr(getattr(error, "response", None), "request", None)
    except RuntimeError:
        # HTTP clients can expose a request property without an attached request.
        request = None
    headers = getattr(request, "headers", None) or {}
    api_key = getattr(client, "api_key", None)
    secrets = {api_key} if isinstance(api_key, str) and api_key else set()
    multi_items = getattr(headers, "multi_items", None)
    header_items = multi_items() if callable(multi_items) else headers.items()
    for name, value in header_items:
        name = name.lower()
        if name in _CREDENTIAL_HEADERS and isinstance(value, str) and value:
            secrets.add(value)
            if name in _COOKIE_HEADERS:
                secrets.update(_cookie_values(value, set_cookie=name == "set-cookie"))
            scheme = _AUTH_VALUE.fullmatch(value)
            if scheme:
                secrets.add(scheme.group(2))

    message = str(error)
    if secrets:
        pattern = "|".join(re.escape(secret) for secret in sorted(secrets, key=len, reverse=True))
        message = re.sub(pattern, "[redacted]", message)
    message = _AUTH_VALUE.sub(r"\1 [redacted]", message)
    message = _OPENAI_KEY.sub("[redacted]", message)
    message = _LABELED_SECRET.sub(r"\1[redacted]", message)
    message = re.sub(r"[\x00-\x1f\x7f]", " ", message)[:2048]
    diagnostics: dict[str, str | int] = {"error_type": type(error).__name__, "error_message": message}
    status = getattr(error, "status_code", None)
    if type(status) is int and 100 <= status <= 599:
        diagnostics["http_status"] = status
    return diagnostics


class ModelInvocationTerminalError(RuntimeError):
    """Terminal model failure that must not be repaired by another Agent step."""

    def __init__(
        self,
        error_code: ModelErrorCode,
        attempts: int,
        *,
        cause: BaseException | None = None,
        message: str | None = None,
        public_detail: str | None = None,
        public_messages: dict[str, str] | None = None,
    ) -> None:
        # Raw causes stay internal. UI boundaries use ``safe_message``; only
        # the shared HTTP layer's sanitized diagnostic may be public_detail.
        if message is None:
            message = str(cause) if cause is not None else error_code.value
        super().__init__(message)
        self.public_messages = public_messages
        self.public_detail = public_detail
        self.error_code = error_code
        self.attempts = attempts
        self.retryable = False
        if cause is not None:
            self.__cause__ = cause

    def safe_message(self, lang: str = "en") -> str:
        if self.public_messages:
            locale = lang.lower().split("-")[0].split("_")[0]
            return self.public_messages.get(locale, self.public_messages["en"])
        message = model_error_summary(self.error_code, lang)
        return f"{message} {self.public_detail}" if self.public_detail else message
