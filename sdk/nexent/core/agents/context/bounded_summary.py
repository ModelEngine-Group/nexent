# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Lossless input partitioning after a confirmed provider input rejection."""

import json
import time

from nexent.core.model_service.service import single_model_attempt


SUMMARY_TIMEOUT_SECONDS = 90
_MAX_SPLIT_DEPTH = 2
_MAX_SUMMARY_CALLS = 8
_OVERFLOW = "MODEL_CONTEXT_EXCEEDED"


def _json(value):
    return json.dumps(value, ensure_ascii=False)


def _partition(blocks):
    if len(blocks) > 1:
        sizes = [len(_json(block).encode()) for block in blocks]
        target = sum(sizes) / 2
        left_size = 0
        for index, size in enumerate(sizes[:-1], 1):
            left_size += size
            if left_size >= target:
                return blocks[:index], blocks[index:]
        return blocks[:-1], blocks[-1:]
    if not blocks:
        return None
    block = blocks[0]
    messages = block.get("messages", [])
    if len(messages) > 1:
        groups = ordered_message_blocks(messages)
        if len(groups) > 1:
            return _partition(groups)
    for index, message in enumerate(messages):
        output = message.get("content")
        if (message.get("role") == "tool" and message.get("tool_call_id")
                and isinstance(output, str) and len(output) > 1):
            middle = len(output) // 2
            return (
                [{**block, "messages": [*messages[:index], {**message, "content": output[:middle]}]}],
                [{"messages": [{**message, "content": output[middle:]}, *messages[index + 1:]]}],
            )
    return None


def ordered_message_blocks(messages):
    """Group each native assistant tool call with its following tool observations."""
    blocks = []
    for message in messages:
        if (message.get("role") == "tool" and blocks
                and blocks[-1]["messages"][0].get("tool_calls")):
            blocks[-1]["messages"].append(message)
        else:
            blocks.append({"messages": [message]})
    return blocks


def summarize_with_splits(material, source_blocks, summarize, *, cancelled=lambda: False, deadline=None):
    """Call once, split explicit overflows at most twice, then merge once."""
    stop = time.monotonic() + SUMMARY_TIMEOUT_SECONDS
    if deadline is not None:
        stop = min(stop, deadline)
    remaining = _MAX_SUMMARY_CALLS

    def call(value):
        nonlocal remaining
        if remaining <= 0 or cancelled() or time.monotonic() >= stop:
            return None, None
        remaining -= 1
        with single_model_attempt(stop):
            result = summarize(_json(value), stop)
        if cancelled() or time.monotonic() >= stop:
            return None, None
        text = result.summary_text
        text = text.strip() if isinstance(text, str) else ""
        return text or None, getattr(result, "failure_category", None)

    def split(blocks, depth):
        if depth >= _MAX_SPLIT_DEPTH:
            return None
        parts = _partition(blocks)
        if parts is None:
            return None
        summaries = []
        for part in parts:
            text, failure = call({"ordered_source": part})
            if text:
                summaries.append(text)
            elif failure == _OVERFLOW and (children := split(part, depth + 1)):
                summaries.extend(children)
            else:
                return None
        return summaries

    text, failure = call(material)
    if text or failure != _OVERFLOW:
        return text
    summaries = split(source_blocks(), 0)
    if summaries is None:
        return None
    merged, _ = call({"ordered_partial_summaries": summaries})
    return merged
