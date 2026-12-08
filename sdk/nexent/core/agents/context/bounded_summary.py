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


def _partition(blocks, *, native=False):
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
            return _partition(groups, native=native)
    if native:
        return _partition_native_calls(messages)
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


def _partition_native_calls(messages):
    """Split a tool group while keeping every included result attached to its original call."""
    if not messages or not messages[0].get("tool_calls"):
        return None
    assistant, *results = messages
    calls = assistant["tool_calls"]
    if len(results) > 1:
        cut = len(results) // 2
        groups = []
        for index, subset in enumerate((results[:cut], results[cut:])):
            identifiers = {result["tool_call_id"] for result in subset}
            group = {**assistant, "tool_calls": [call for call in calls if call["id"] in identifiers]}
            if index:
                group["content"] = None
            groups.append([{"messages": [group, *subset]}])
        return tuple(groups)
    if len(results) != 1:
        return None
    result = results[0]
    output = result.get("content")
    if (isinstance(output, list) and len(output) == 1 and isinstance(output[0], dict)
            and output[0].get("type") == "text"):
        output = output[0].get("text")
    if not isinstance(output, str) or len(output) <= 1:
        return None
    cut = len(output) // 2
    return ([{"messages": [assistant, {**result, "content": output[:cut]}]}],
            [{"messages": [{**assistant, "content": None}, {**result, "content": output[cut:]}]}])


def validate_native_summary_pairs(messages):
    """Reject incomplete or ambiguous provider tool transactions before dispatch."""
    for block in ordered_message_blocks(messages):
        first, *rest = block["messages"]
        calls = first.get("tool_calls") or []
        if not calls and first.get("role") != "tool":
            continue
        expected = {call["id"] for call in calls}
        observed = {result.get("tool_call_id") for result in rest if result.get("role") == "tool"}
        if not expected or expected != observed or len(calls) != len(expected) or len(rest) != len(expected):
            raise ValueError("Native summary tool calls must have exactly one matching result")


def ordered_message_blocks(messages):
    """Keep native call groups and CodeAgent actions with their observations."""
    blocks = []
    for message in messages:
        previous = blocks[-1]["messages"][0] if blocks else {}
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
        code_result = message.get("role") == "tool-response" or (
            message.get("role") == "user" and isinstance(content, str) and content.lstrip().startswith("<RESULT>")
        )
        if ((message.get("role") == "tool" and previous.get("tool_calls"))
                or (code_result and previous.get("role") == "assistant" and not previous.get("tool_calls"))):
            blocks[-1]["messages"].append(message)
        else:
            blocks.append({"messages": [message]})
    return blocks


def summarize_with_splits(material, source_blocks, summarize, *, cancelled=lambda: False, deadline=None, native=False):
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
            result = summarize(value if native else _json(value), stop)
        if cancelled() or time.monotonic() >= stop:
            return None, None
        text = result.summary_text
        text = text.strip() if isinstance(text, str) else ""
        return text or None, getattr(result, "failure_category", None)

    def split(blocks, depth):
        if depth >= _MAX_SPLIT_DEPTH:
            return None
        parts = _partition(blocks, native=native)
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


def summarize_messages(messages, generate, *, cancelled=lambda: False, deadline=None):
    """Summarize conversation messages without serializing them into prompt text."""
    source = [message for message in messages if message.get("role") not in {"system", "developer"}]
    if not source:
        return None

    def summarize(value, _deadline):
        if "ordered_partial_summaries" in value:
            batch = [{"role": "assistant", "content": text} for text in value["ordered_partial_summaries"]]
        elif "messages" in value:
            batch = value["messages"]
        else:
            batch = [message for block in value["ordered_source"] for message in block["messages"]]
        return generate(batch)

    return summarize_with_splits({"messages": source}, lambda: ordered_message_blocks(source), summarize,
                                 cancelled=cancelled, deadline=deadline, native=True)
