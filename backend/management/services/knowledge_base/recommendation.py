# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Recommend authorized knowledge metadata without changing Agent bindings."""

from typing import Any

from nexent.core.concurrency import run_blocking

from contracts.constants.constants import MANAGED_KNOWLEDGE_TOOL_NAMES as MANAGED_KNOWLEDGE_NAMES
from infrastructure.agentos_identity import ServicePrincipal
from management.services.knowledge_base.inventory import visible_knowledge_records
from infrastructure.nl2agent_binding_facts import selection_values as selection_values
from infrastructure.nl2agent_knowledge_ranking import (
    aidp_knowledge_metadata,
)
from infrastructure.nl2agent_knowledge_ranking import (
    merge_selection as merge_selection,
)
from infrastructure.nl2agent_knowledge_ranking import (
    rank_knowledge as rank_knowledge,
)


def _aidp_catalog(user_id, tenant_id):
    from management.services.knowledge_base.scope import (
        _resolve_aidp_access_snapshot,
    )

    snapshot = _resolve_aidp_access_snapshot(user_id, tenant_id)
    return aidp_knowledge_metadata(snapshot.accessible_rows)


async def load_visible_knowledge(tool_name: str, *, user_id: str, tenant_id: str) -> list[dict[str, Any]]:
    """Read only the authorized catalog, including its stored summary."""
    if tool_name == 'aidp_search':
        return await run_blocking('recommendation-aidp-catalog', _aidp_catalog, user_id, tenant_id,
                                  lane='data-process', owner='management.knowledge_base')
    rows = await visible_knowledge_records(ServicePrincipal(user_id, tenant_id))
    return [{'id': str(row['knowledge_id']), 'binding_value': row['index_name'],
             'name': row.get('knowledge_name') or row['index_name'],
             'description': row.get('knowledge_describe') or '', 'summary': row.get('knowledge_describe') or ''}
            for row in rows if row.get('knowledge_id') is not None]
