# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Local trajectory fields for a native tool call rejected before dispatch."""

TOOL_ARGUMENT_REJECTION_SPAN = "jiuwen.tool_arguments.rejected"
MAX_DIAGNOSTIC_NAME_LENGTH = 128
MAX_MISSING_FIELDS = 5
TOOL_ARGUMENT_REASON_CODES = frozenset({
    "arguments_invalid_json", "arguments_not_object", "arguments_duplicate_key", "arguments_unparsed",
    "arguments_required", "arguments_wrong_type", "arguments_extra_fields", "arguments_unsupported_value",
    "arguments_schema_mismatch",
})


def valid_diagnostic_name(value):
    """Keep complete identifiers only, without control characters or ambiguous truncation."""
    return (
        isinstance(value, str) and 0 < len(value) <= MAX_DIAGNOSTIC_NAME_LENGTH
        and bool(value.strip()) and value.isprintable()
    )
