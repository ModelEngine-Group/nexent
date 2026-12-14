# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Northbound MCP header passthrough — Phase 1 helpers.

This module owns every piece of logic that bridges a northbound ``metadata``
reserved field (``_mcp_headers`` / ``_mcp_headers_by_server``) into the MCP
HTTP session, plus the ``${HeaderName}`` placeholder resolution engine that
lets admin-authored MCP static headers defer identity fields to the request.

Design contract in ``nexent-doc/nexent/northbound-mcp-header-passthrough/``.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from contracts.errors.exceptions import AppException

from infrastructure.mcp_header_passthrough import (
    apply_bound_mcp_headers,
    validate_mcp_header_passthrough,
)
from infrastructure.mcp_header_passthrough import (
    extract_passthrough_headers as extract_passthrough_headers,
)
from infrastructure.mcp_header_passthrough import (
    merge_static_priority as merge_static_priority,
)
from infrastructure.mcp_header_passthrough import (
    resolve_placeholders as resolve_placeholders,
)
from infrastructure.mcp_header_passthrough import (
    route_passthrough_headers as route_passthrough_headers,
)
from infrastructure.mcp_snapshot_headers import (
    prepare_bound_mcp_header_metadata as prepare_bound_mcp_header_metadata,
)

logger = logging.getLogger("northbound-mcp-passthrough")


def apply_mcp_header_passthrough(
    mcp_host: List[Any],
    metadata: Optional[Dict[str, Any]],
    *,
    agent_id: int,
    tenant_id: str,
    version_no: int,
    run_id: str,
) -> None:
    """Run every Phase 1 step against ``mcp_host`` in place.

    Call this AFTER the MCP host list has been assembled (static auth +
    custom headers from DB are already present) but BEFORE the list is
    handed to ``build_run_info``.  The function is deliberately defensive:
    a malformed ``mcp_host`` list leaves no trace, and a missing agent
    record is treated as "passthrough disabled" — never open the flood
    gate on a failed lookup.
    """
    if not isinstance(mcp_host, list) or not mcp_host:
        return

    from management.db.agent.repository import search_agent_info_by_agent_id

    try:
        agent_record = search_agent_info_by_agent_id(
            agent_id=agent_id,
            tenant_id=tenant_id,
            version_no=version_no,
        ) or {}
    except Exception:
        # Never open the flood gate on a failed lookup.
        logger.warning(
            "agent_id=%s run_id=%s event=agent_lookup_failed passthrough_disabled",
            agent_id, run_id,
        )
        agent_record = {}

    # Pre-check: raise AppException before any mutation happens.  Callers that
    # want HTTP 400 instead of SSE error must run the same check BEFORE the
    # StreamingResponse is returned — this guard keeps the error semantics
    # identical everywhere apply() is called from.
    try:
        validate_mcp_header_passthrough(metadata, mcp_host)
    except AppException:
        raise
    except Exception:
        # validate never raises non-AppException in happy-path failures, but
        # a malformed mcp_host or metadata dict should be treated exactly
        # like the rest of apply — never let a tool-side issue crash the run.
        logger.warning(
            "agent_id=%s run_id=%s event=passthrough_precheck_failed",
            agent_id, run_id,
            exc_info=True,
        )

    passthrough_allowed = bool(
        agent_record.get("allow_mcp_header_passthrough", False)
    )

    apply_bound_mcp_headers(
        mcp_host, metadata, passthrough_allowed=passthrough_allowed, agent_id=agent_id, run_id=run_id,
    )
