# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Local trajectory fields for a native tool call rejected before dispatch."""

TOOL_ARGUMENT_REJECTION_SPAN = "jiuwen.tool_arguments.rejected"
ACTION_REJECTION_SPAN = "agent.action.rejected"
ARGUMENT_REJECTION_SPAN = "agent.tool_arguments.rejected"
MAX_DIAGNOSTIC_NAME_LENGTH = 128
MAX_MISSING_FIELDS = 5
TOOL_ARGUMENT_REASON_CODES = frozenset({
    "arguments_invalid_json", "arguments_not_object", "arguments_duplicate_key", "arguments_unparsed",
    "arguments_required", "arguments_wrong_type", "arguments_extra_fields", "arguments_unsupported_value",
    "arguments_schema_mismatch",
})
ACTION_REASON_CODES = frozenset({"action_malformed", "action_protocol", "action_truncated"})


def valid_diagnostic_name(value):
    """Keep complete identifiers only, without control characters or ambiguous truncation."""
    return (
        isinstance(value, str) and 0 < len(value) <= MAX_DIAGNOSTIC_NAME_LENGTH
        and bool(value.strip()) and value.isprintable()
    )


def rejection_phase(request_id, reason, name=None, missing_fields=(), *, span_name=ARGUMENT_REJECTION_SPAN, call_index=None):
    """Bind a rejected action to its actual model request, without recording argument values."""
    from .phase_capture import trace_phase

    attributes = {"nexent.diagnostic_code": reason}
    if valid_diagnostic_name(request_id):
        attributes["nexent.logical_request_id"] = request_id
    if valid_diagnostic_name(name):
        attributes["tool.name"] = name
    if call_index is not None:
        attributes["nexent.call_index"] = call_index
    fields = tuple(field for field in missing_fields if valid_diagnostic_name(field))[:MAX_MISSING_FIELDS]
    if fields:
        attributes["nexent.missing_fields"] = fields
    return trace_phase(span_name, attributes=attributes)


def record_action_rejection(message, error):
    """Record an existing pre-dispatch protocol error without affecting repair or retries."""
    request_id = getattr(message, "model_request_id", None)
    reason = {
        "malformed_action": "action_malformed",
        "truncated_generation": "action_truncated",
    }.get(error.reason.value, "action_protocol")
    with rejection_phase(request_id, reason, span_name=ACTION_REJECTION_SPAN) as phase:
        phase.set_attribute("nexent.business_status", "failed")
        phase.set_attribute("error.type", type(error).__name__)
    if valid_diagnostic_name(request_id):
        error.trajectory_rejection = (request_id, reason)
