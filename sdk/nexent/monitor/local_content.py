# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Keep local telemetry content within JSON DTOs and remove credential fields."""

import json
import re
from dataclasses import fields, is_dataclass
from enum import Enum
from types import FunctionType, MethodType
from urllib.parse import quote, unquote_plus, urlsplit, urlunsplit

from pydantic import BaseModel


_CREDENTIAL_FIELDS = frozenset(
    {
        "authorization",
        "proxy_authorization",
        "cookie",
        "set_cookie",
        "api_key",
        "x_api_key",
        "apikey",
        "token",
        "access_token",
        "refresh_token",
        "secret_key",
        "client_secret",
        "password",
        "passwd",
        "private_key",
        "credential",
        "credentials",
        "otlp_headers",
        "headers",
    }
)

_URL_PATTERN = re.compile(r"https?://[^\s<>\"'`\\，。；]+", re.IGNORECASE)
_URL_CREDENTIAL_FIELDS = _CREDENTIAL_FIELDS | {
    "x_amz_signature", "x_amz_credential", "x_amz_security_token",
    "awsaccesskeyid", "signature", "securitytoken", "x_goog_signature",
    "x_goog_credential", "googleaccessid", "ossaccesskeyid", "x_oss_signature",
    "x_oss_credential", "sig", "auth", "key",
}
_URL_REDACTED = "REDACTED_CREDENTIAL"


def is_credential_field(key):
    """Recognize credential field names across JSON and OTLP attributes."""
    return key.lower().replace("-", "_") in _CREDENTIAL_FIELDS


def _redact_url_parameters(query, depth):
    parts = []
    for part in query.split("&"):
        key, separator, value = part.partition("=")
        normalized = unquote_plus(key, errors="strict").lower().replace("-", "_")
        if separator and normalized in _URL_CREDENTIAL_FIELDS:
            parts.append(f"{key}={_URL_REDACTED}")
            continue
        decoded = unquote_plus(value, errors="strict")
        cleaned = _redact_urls(decoded, depth + 1) if _URL_PATTERN.search(decoded) else decoded
        parts.append(f"{key}={quote(cleaned, safe='')}" if cleaned != decoded else part)
    return "&".join(parts)


def _redact_urls(text, depth=0):
    """Sanitize URL credentials in a detached payload, including encoded proxy URLs."""
    if depth > 8:
        raise ValueError("Local URL nesting exceeds 8 levels")

    def replace(match):
        original = match.group()
        value, suffix = original, ""
        # Preserve surrounding prose and Markdown punctuation outside the URL.
        while value and (
            value[-1] in ",.;"
            or (value[-1] == ")" and value.count(")") > value.count("("))
            or (value[-1] == "]" and value.count("]") > value.count("["))
            or (value[-1] == "}" and value.count("}") > value.count("{"))
        ):
            suffix, value = value[-1] + suffix, value[:-1]
        parsed = urlsplit(value)
        netloc = parsed.netloc
        if "@" in netloc:
            netloc = f"{_URL_REDACTED}@{netloc.rsplit('@', 1)[1]}"
        query = _redact_url_parameters(parsed.query, depth)
        fragment = _redact_url_parameters(parsed.fragment, depth) if "=" in parsed.fragment else parsed.fragment
        if (netloc, query, fragment) == (parsed.netloc, parsed.query, parsed.fragment):
            return original
        return urlunsplit((parsed.scheme, netloc, parsed.path, query, fragment)) + suffix

    return _URL_PATTERN.sub(replace, text)


def local_capture_configured(config):
    """Recognize independent local capture and the legacy local-only provider."""
    if getattr(config, 'capture_local_traces', False) is True:
        return True
    sink = getattr(config, 'provider', None)
    return (getattr(config, 'export_traces', False) is True
            and type(sink) is str and sink == 'local_file')


def local_capture_enabled(manager):
    """Use concrete configuration values; permissive test doubles must stay disabled."""
    return (
        getattr(manager, 'is_enabled', False) is True
        and local_capture_configured(getattr(manager, '_config', None))
    )


def _redact_json_text(text, clean, depth):
    shadowed_secret = False

    def object_from_pairs(pairs):
        nonlocal shadowed_secret
        obj = {}
        for key, value in pairs:
            if key in obj and clean(obj[key], depth + 1) != obj[key]:
                shadowed_secret = True
            obj[key] = value
        return obj

    try:
        decoded = json.loads(text, object_pairs_hook=object_from_pairs)
    except json.JSONDecodeError:
        return _redact_urls(text)
    sanitized = clean(decoded, depth + 1)
    # Keep original whitespace and escapes only when every original value was safe.
    if not shadowed_secret and sanitized == decoded:
        return text
    return json.dumps(sanitized, ensure_ascii=False, allow_nan=False)


def local_content_value(value, *, redact_json_strings=False):
    """Convert supported SDK DTOs without inspecting arbitrary runtime services."""
    def clean(item, depth=0):
        if depth > 64:
            raise ValueError("Local content nesting exceeds 64 levels")
        if isinstance(item, Enum):
            return clean(item.value, depth + 1)
        if isinstance(item, str):
            if redact_json_strings and item.lstrip().startswith(('{', '[', '"')):
                return _redact_json_text(item, clean, depth)
            return _redact_urls(item)
        if item is None or type(item) in {int, float, bool}:
            return item
        if isinstance(item, dict):
            result = {}
            for key, value in item.items():
                if not isinstance(key, str):
                    raise ValueError("Local content keys must be strings")
                if not is_credential_field(key):
                    result[key] = clean(value, depth + 1)
            return result
        if isinstance(item, (list, tuple)):
            return [clean(value, depth + 1) for value in item]
        if isinstance(item, BaseModel):
            return clean(item.model_dump(mode='python', exclude={'raw'}), depth + 1)
        if is_dataclass(item) and not isinstance(item, type):
            return clean({field.name: getattr(item, field.name) for field in fields(item)
                          if field.name != 'raw'}, depth + 1)
        if isinstance(item, (FunctionType, MethodType)):
            return {'type': 'callable_reference', 'name': item.__name__,
                    'implementation': f'{item.__module__}.{item.__qualname__}'}
        from smolagents.tools import BaseTool

        from nexent.core.agents.resources.subagents import SubAgentToolWrapper

        if isinstance(item, (BaseTool, SubAgentToolWrapper)):
            return {'type': 'tool_reference', 'name': str(item.name),
                    'implementation': f'{type(item).__module__}.{type(item).__qualname__}'}
        raise ValueError("Local content must be a JSON DTO")

    return clean(value)


def safe_local_content(value, *, redact_json_strings=False):
    cleaned = local_content_value(value, redact_json_strings=redact_json_strings)
    return cleaned if isinstance(cleaned, str) else json.dumps(cleaned, ensure_ascii=False, allow_nan=False)


def set_local_span_content(span, field, value):
    """Attach a private body or mark its capture gap without affecting business execution."""
    try:
        span.set_attribute(f'nexent.local.{field}.value', safe_local_content(value, redact_json_strings=True))
    except Exception:
        try:
            span.set_attributes({'nexent.local.nexent.trajectory.gap': True,
                                 f'nexent.local.nexent.availability.{field}': 'serialization_failed'})
        except Exception:
            pass
