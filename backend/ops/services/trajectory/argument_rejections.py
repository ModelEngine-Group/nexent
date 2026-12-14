# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Relate pre-dispatch rejections to their model response and terminal agent."""

from collections import defaultdict

from nexent.monitor.tool_arguments import (
    ACTION_REASON_CODES,
    ACTION_REJECTION_SPAN,
    ARGUMENT_REJECTION_SPAN,
    MAX_MISSING_FIELDS,
    TOOL_ARGUMENT_REASON_CODES,
    TOOL_ARGUMENT_REJECTION_SPAN,
    valid_diagnostic_name,
)

from infrastructure.trace.trajectory_reader import Text


def _identifier(value):
    if isinstance(value, Text) and len(value) != value.char_count:
        return None
    return str(value) if valid_diagnostic_name(value) else None


def _diagnostic(request_id, reason, *, action, allow_unlinked=False):
    request_id = _identifier(request_id)
    reason = _identifier(reason)
    if reason not in (ACTION_REASON_CODES if action else TOOL_ARGUMENT_REASON_CODES):
        return None
    if request_id:
        return {"request_id": request_id, "reason": reason}
    if allow_unlinked:
        return {"reason": reason}
    return None


def attach_argument_rejections(spans, nodes, aliases):
    rejections = {}
    terminal_agents = []
    for key, (span, attrs) in spans.items():
        node = nodes[aliases[key]]
        if node["status"] not in ("failed", "error"):
            continue
        if node["kind"] == "phase" and span.get("name") in (
            TOOL_ARGUMENT_REJECTION_SPAN, ARGUMENT_REJECTION_SPAN, ACTION_REJECTION_SPAN,
        ):
            diagnostic = _diagnostic(
                attrs.get("nexent.logical_request_id"), attrs.get("nexent.diagnostic_code"),
                action=span["name"] == ACTION_REJECTION_SPAN,
                allow_unlinked="nexent.logical_request_id" not in attrs,
            )
            if not diagnostic:
                continue
            tool = _identifier(attrs.get("tool.name"))
            if tool:
                diagnostic["tool_name"] = tool
            fields = attrs.get("nexent.missing_fields")
            if diagnostic["reason"] == "arguments_required" and isinstance(fields, list):
                names = [name for field in fields[:MAX_MISSING_FIELDS] if (name := _identifier(field))]
                if names:
                    diagnostic["missing_fields"] = names
            node["tool_argument_rejection"] = diagnostic
            if "request_id" not in diagnostic:
                continue
            identity = (span["traceId"], diagnostic["request_id"])
            # Keep duplicate records on their own phases without guessing which one applies.
            rejections[identity] = None if identity in rejections else diagnostic
        elif node["kind"] == "agent" and attrs.get("nexent.terminal.error_category") in (
            "INVALID_TOOL_ARGUMENTS", "INVALID_ACTION",
        ):
            diagnostic = _diagnostic(
                attrs.get("nexent.terminal.request_id"), attrs.get("nexent.terminal.diagnostic_code"),
                action=attrs["nexent.terminal.error_category"] == "INVALID_ACTION",
            )
            if diagnostic:
                terminal_agents.append((node, (span["traceId"], diagnostic["request_id"]), diagnostic))

    for node, identity, terminal in terminal_agents:
        rejected = rejections.get(identity)
        if rejected and rejected["reason"] == terminal["reason"]:
            terminal = rejected
        node["tool_argument_rejection"] = terminal

    if not rejections:
        return
    completed = defaultdict(list)
    for key, (span, attrs) in spans.items():
        if span.get("name") != "model.attempt":
            continue
        node = nodes[aliases[key]]
        identity = (span["traceId"], _identifier(attrs.get("nexent.logical_request_id")))
        if rejections.get(identity) and node["kind"] == "model" and node["status"] == "completed":
            completed[identity].append(node)
    for identity, attempts in completed.items():
        if len(attempts) == 1:
            attempts[0]["tool_argument_rejection"] = rejections[identity]
