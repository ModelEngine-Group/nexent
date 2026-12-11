# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Build and join one plain-text continuation without replaying actions."""

import re
from uuid import uuid4

from nexent.core.model_service.contracts import ModelError, ModelMessage


_ACTION_MARKER = re.compile(
    r"<\s*/?\s*(?:code|tool_call|execute|python|think|final_answer)\b|<\|[^<>]+\|>"
    r"|(?:^|\n)\s*(?:Code|Calling tools|Observation):|\x60\x60\x60",
    re.IGNORECASE,
)


def prose(message):
    if message.tool_calls or message.refusal is not None or message.provider_metadata.get("truncated_tool_output"):
        return None
    if any(part.get("type") != "text" or not isinstance(part.get("text"), str)
           for part in message.content_parts):
        return None
    text = "".join(part["text"] for part in message.content_parts)
    return text if text.strip() and not _ACTION_MARKER.search(text) else None


def continuation_request(request, prefix):
    return request.model_copy(update={
        "request_id": uuid4().hex, "purpose": "text_continuation", "stream": False, "tools": [],
        "messages": [*request.messages,
                     ModelMessage(semantic_role="assistant", content_parts=[{"type": "text", "text": prefix}]),
                     ModelMessage(semantic_role="user", content_parts=[{"type": "text", "text":
                         "Continue from the exact point the answer stopped. Output only new prose. "
                         "Do not repeat the answer or use tools or executable actions."}])],
    })


def window_exhausted(message, request):
    if message.provider_metadata.get("length_reason") != "context_length_exceeded":
        return None
    return ModelError(category="MODEL_CONTEXT_EXCEEDED", scope="provider", retryable=False,
                      safe_message="The model service context limit was exceeded.", request_id=request.request_id)


def merge_continuation(original, prefix, continuation):
    tail = prose(continuation)
    if continuation.finish_reason != "stop" or not tail:
        return None
    if tail.strip() in prefix or (tail.lstrip().startswith(prefix.lstrip()[:64]) and prefix.strip() in tail):
        return None
    limit = min(len(prefix), len(tail), 4096)
    overlap = next((size for size in range(limit, 7, -1) if tail.startswith(prefix[-size:])), 0)
    suffix = tail[overlap:]
    if not suffix.strip():
        return None
    message = continuation.model_copy(update={
        "content_parts": [{"type": "text", "text": prefix + suffix}],
        "reasoning_parts": original.reasoning_parts,
        "message_id": original.message_id,
    })
    return message, suffix
