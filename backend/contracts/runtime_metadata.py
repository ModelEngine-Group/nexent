# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compatibility exports for the AgentOS v1 package."""

from nexent_agentos.runtime_metadata import (
    ALLOWED_MCP_HEADER_KEYS as ALLOWED_MCP_HEADER_KEYS,
    FORBIDDEN_HOP_BY_HOP_KEYS as FORBIDDEN_HOP_BY_HOP_KEYS,
    MAX_MCP_HEADERS_TOTAL_BYTES as MAX_MCP_HEADERS_TOTAL_BYTES,
    MAX_MCP_HEADER_VALUE_BYTES as MAX_MCP_HEADER_VALUE_BYTES,
    MAX_RUNTIME_METADATA_ARRAY_ITEMS as MAX_RUNTIME_METADATA_ARRAY_ITEMS,
    MAX_RUNTIME_METADATA_BYTES as MAX_RUNTIME_METADATA_BYTES,
    MAX_RUNTIME_METADATA_DEPTH as MAX_RUNTIME_METADATA_DEPTH,
    MAX_RUNTIME_METADATA_KEYS as MAX_RUNTIME_METADATA_KEYS,
    MAX_RUNTIME_METADATA_KEY_LENGTH as MAX_RUNTIME_METADATA_KEY_LENGTH,
    RuntimeMetadataValidationCode as RuntimeMetadataValidationCode,
    RuntimeMetadataValidationError as RuntimeMetadataValidationError,
    _RESERVED_PREFIX as _RESERVED_PREFIX,
    _is_passthrough_header_allowed as _is_passthrough_header_allowed,
    _validate_mcp_headers_reserved_fields as _validate_mcp_headers_reserved_fields,
    _validate_single_mcp_header_dict as _validate_single_mcp_header_dict,
    canonical_runtime_metadata_json as canonical_runtime_metadata_json,
    runtime_metadata_hash as runtime_metadata_hash,
    runtime_metadata_size_bytes as runtime_metadata_size_bytes,
    strip_reserved_runtime_metadata_fields as strip_reserved_runtime_metadata_fields,
    validate_runtime_metadata as validate_runtime_metadata,
)
