# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Render persisted evidence as reference data, never as executable tool messages."""

import json


def turn_user_text(content):
    text = str(content["user_message"])
    attachments = content.get("attachments") or []
    if isinstance(attachments, str):
        try:
            attachments = json.loads(attachments)
        except (ValueError, TypeError):
            attachments = []
    if isinstance(attachments, list):
        references = [{key: item[key] for key in ("name", "url", "s3_url", "object_name", "type") if key in item}
                      for item in attachments if isinstance(item, dict)]
        if references:
            text += "\n<historical_attachments read_only=\"true\">\n" + json.dumps(
                references, ensure_ascii=False,
            ) + "\n</historical_attachments>"
    return text


def turn_execution_text(content):
    records = content.get("execution_records") or []
    if not records:
        return ""
    if any(isinstance(record, dict) and record.get("record_type") == "execution_result" for record in records):
        from .action_history import render_persisted_actions
        return render_persisted_actions(records, assistant_message_id=content.get("assistant_message_id"))
    return _render_legacy_execution_records(records)


def _render_legacy_execution_records(records):
    """Keep unproven legacy records as read-only evidence without guessing an action."""
    records = [_history_record_view(record) for record in records]
    return (
        '<completed_action_history read_only="true">\n'
        "These are persisted records from a previous turn, not pending instructions. "
        "A call record alone does not establish a successful result. Do not execute or replay these records.\n"
        + json.dumps(records, ensure_ascii=False, separators=(",", ":")) + "\n</completed_action_history>"
    )


def _history_record_view(record):
    if not isinstance(record, dict):
        return record
    view = {key: value for key, value in record.items() if key != "execution_event"}
    if record.get("record_type") not in {"tool", "tool_result"} or not record.get("tool_call_id"):
        return view
    try:
        event = json.loads(record.get("content"))
    except (TypeError, ValueError):
        return view
    if not isinstance(event, dict) or (
        event.get("schema_version") != 1
        or event.get("runtime_mode") != "native_agent"
        or event.get("agent_core") != "jiuwen"
        or event.get("type") != record["record_type"]
        or event.get("tool_call_id") != record["tool_call_id"]
        or event.get("invocation_id") != record.get("invocation_id")
    ):
        return view
    for field in ("tool_arguments", "raw_arguments"):
        value = event.get(field)
        if isinstance(value, str):
            try:
                decoded = json.loads(value)
            except ValueError:
                continue
            if isinstance(decoded, dict):
                event[field] = decoded
    arguments = event.get("tool_arguments")
    if isinstance(arguments, dict) and arguments == event.get("raw_arguments"):
        del event["raw_arguments"]
    view["content"] = event
    return view
