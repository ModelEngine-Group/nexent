# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read persisted descriptions for system-managed local tools."""

import logging
from typing import Optional

from infrastructure.rdb.local_tool_records import read_local_tool_descriptions

logger = logging.getLogger(__name__)

SYSTEM_TOOL_DESCRIPTION_NAMES = (
    "parallel_executor",
    "store_memory",
    "search_memory",
    "download_from_s3",
    "upload_to_s3",
    "knowledge_base_search",
)


def read_system_tool_descriptions(
    tenant_id: Optional[str],
) -> dict[str, tuple[Optional[str], Optional[str]]]:
    """Return effective (English, Chinese) descriptions for system-managed tools.

    Description metadata must never block a run when the database is unavailable
    or the migration has not been applied yet, so a failed read degrades to empty
    descriptions with a warning.
    """
    if not tenant_id:
        return {}
    try:
        return read_local_tool_descriptions(tenant_id, SYSTEM_TOOL_DESCRIPTION_NAMES)
    except Exception as exc:
        logger.warning(
            "event=system_tool_descriptions_unavailable error_type=%s", type(exc).__name__,
        )
        return {}


def system_tool_description(
    descriptions: dict[str, tuple[Optional[str], Optional[str]]],
    name: str,
) -> tuple[Optional[str], Optional[str]]:
    """Return one tool's (English, Chinese) description pair."""
    return descriptions.get(name, (None, None))
