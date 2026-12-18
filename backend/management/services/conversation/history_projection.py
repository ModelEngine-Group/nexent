# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json

from nexent.core.agents.output.answer import (
    AnswerBoundaryError,
    PublicTextFilter,
    normalize_public_answer,
)

from nexent.core.agents.output.creator_events import unpack_creator_event
from nexent.core.agents.output.stream_adapter import NexentOutputAdapter, _native
from nexent.core.agents.output.native_events import is_runtime_event


def normalize_nexent_history(events, status=None):
    """Decode saved envelopes only; never interpret JSON inside ordinary model text."""
    adapter = NexentOutputAdapter(channel="history")
    output = []
    for event in events:
        event = dict(event)
        creator = unpack_creator_event(event.get("content", ""), event.get("type"))
        if creator is not None:
            event = {**event, **creator, "unit_index": event.get("unit_index", creator.get("unit_index"))}
        try:
            nested = json.loads(event.get("content", ""))
        except (ValueError, TypeError):
            nested = None
        if isinstance(nested, dict) and _native(nested) and nested.get("type") == event.get("type"):
            event = {**event, **nested, "unit_index": event.get("unit_index", nested.get("unit_index"))}
        output.extend(adapter.push(event))
    if status not in {"streaming", "pending", "running"}:
        output.extend(adapter.close(status))
    providers = {e.get("tool_call_id"): e["provider_call_id"] for e in output
                 if e.get("type") == "execution_logs" and e.get("provider_call_id")}
    finals = {(e.get("invocation_id"), e.get("step_id")) for e in output
              if e.get("type") == "final_answer" and e.get("reclassify_step")}
    for event in output:
        if event.get("type") == "tool" and not event.get("provider_call_id"):
            event["provider_call_id"] = providers.get(event.get("tool_call_id"))
    return [e for e in output if not (e.get("type") == "model_output_thinking"
            and e.get("block_id") and (e.get("invocation_id"), e.get("step_id")) in finals)], (status if status in {"streaming", "pending", "running"} else adapter.status or status)


def _restore_duplicate_runtime_envelope(event):
    """Repair the old non-text double wrapper only when all event metadata agrees."""
    if event.get("type") not in {"step_count", "tool", "tool_result", "step_observation", "run_terminal"}:
        return event
    try:
        nested = json.loads(event.get("content", ""))
    except (ValueError, TypeError):
        return event
    if (
        isinstance(nested, dict)
        and is_runtime_event(nested)
        and {key: value for key, value in nested.items() if key != "content"}
        == {key: value for key, value in event.items() if key != "content"}
    ):
        return nested
    return event


def project_runtime_history(content, units):
    """Clean proven runtime records for display without rewriting audit data or user messages."""
    parsed = []
    for unit in units:
        try:
            event = json.loads(unit.get("unit_content", ""))
        except (ValueError, TypeError):
            event = None
        parsed.append(event if isinstance(event, dict) and is_runtime_event(event) else None)
    if not any(parsed):
        return content, units, False
    native_invocations = {e.get("invocation_id") for e in parsed if e}
    filters = {}
    projected = []
    invalid_root = False

    def final(text):
        try:
            return normalize_public_answer(text), False
        except AnswerBoundaryError:
            return "", True

    for unit, event in zip(units, parsed):
        item = dict(unit)
        if event:
            if event.get("type") == item.get("unit_type"):
                event = _restore_duplicate_runtime_envelope(event)
            event = dict(event)
            kind = event.get("type")
            if kind in {"model_output", "model_output_thinking", "model_output_deep_thinking"}:
                key = (event.get("turn_id"), event.get("invocation_id"), event.get("block_id"), kind)
                event["content"] = filters.setdefault(key, PublicTextFilter()).push(event.get("content", ""))
            elif kind == "run_terminal" and event.get("status") == "completed":
                # A terminal clarification intentionally has no final answer. Keep
                # its explicit state without weakening normal answer validation.
                waiting = (event.get("end_reason") == "awaiting_input"
                           and event.get("final_content") == ""
                           and event.get("final_block_ids") == []
                           and event.get("error") is None)
                event["final_content"], invalid = ("", False) if waiting else final(event.get("final_content", ""))
                if invalid:
                    event.update(status="failed", final_block_ids=[], end_reason="JIUWEN_FINAL_OUTPUT_INVALID",
                                 error={"category": "JIUWEN_FINAL_OUTPUT_INVALID", "scope": "protocol",
                                        "retryable": False, "safe_message": "JIUWEN_FINAL_OUTPUT_INVALID"})
                    invalid_root |= not event.get("invocation_id")
                # Persisted terminal content also carries a serialized RunResult.
                # Keep both representations consistent for all existing consumers.
                if "content" in event:
                    event["content"] = json.dumps({key: event[key] for key in (
                        "turn_id", "status", "end_reason", "final_content", "final_block_ids", "error"
                    ) if key in event}, ensure_ascii=False)
            item["unit_content"] = json.dumps(event, ensure_ascii=False)
        elif item.get("unit_type") == "final_answer" and item.get("invocation_id") in native_invocations:
            item["unit_content"], invalid = final(item.get("unit_content", ""))
            invalid_root |= invalid and not item.get("invocation_id")
        projected.append(item)
    if None in native_invocations:
        content, invalid = final(content) if content else (content, False)
        invalid_root |= invalid
    return content, projected, invalid_root
