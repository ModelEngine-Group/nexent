# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Errors shared by AgentOS clients and hosts."""

from enum import Enum


class RuntimeMetadataValidationCode(str, Enum):
    """Internal runtime metadata validation reason codes."""

    INVALID_METADATA_TYPE = "INVALID_METADATA_TYPE"
    METADATA_TOO_DEEP = "METADATA_TOO_DEEP"
    METADATA_TOO_MANY_ITEMS = "METADATA_TOO_MANY_ITEMS"
    METADATA_TOO_LARGE = "METADATA_TOO_LARGE"
    # Phase 1: MCP header passthrough
    MCP_HEADER_TYPE_INVALID = "MCP_HEADER_TYPE_INVALID"
    MCP_HEADER_KEY_FORBIDDEN = "MCP_HEADER_KEY_FORBIDDEN"
    MCP_HEADER_VALUE_TOO_LARGE = "MCP_HEADER_VALUE_TOO_LARGE"
    MCP_HEADER_ROUTE_NOT_FOUND = "MCP_HEADER_ROUTE_NOT_FOUND"


class RuntimeMetadataValidationError(ValueError):
    """Describe a runtime metadata validation failure without retaining values."""

    def __init__(self, code: RuntimeMetadataValidationCode, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


class RuntimeServiceUnavailableError(Exception):
    """Raised when northbound cannot connect to the runtime service."""

    pass


class RuntimeServiceTimeoutError(Exception):
    """Raised when a request to the runtime service times out."""

    pass


class RuntimeUpstreamError(Exception):
    """Preserve an explicit error response returned by the runtime service."""

    def __init__(self, status_code: int, content: bytes, headers: dict[str, str]):
        super().__init__(f"Runtime service returned HTTP {status_code}")
        self.status_code = status_code
        self.content = content
        self.headers = headers


class ConversationRunError(Exception):
    """A rejected conversation operation, optionally associated with a claimed run."""

    def __init__(self, status_code: int, detail: str | dict):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.claimed_run_id: str | None = None

    @property
    def already_active(self) -> bool:
        return self.status_code == 409 and self.detail == {"code": "AGENTOS_RUN_ALREADY_ACTIVE"}
