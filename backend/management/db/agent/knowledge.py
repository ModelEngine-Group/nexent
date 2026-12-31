# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Versioned dependency reads for published knowledge source projection."""

from collections import defaultdict

from sqlalchemy import select, tuple_

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict
from management.db.models import AgentInfo, AgentRelation, SkillInstance, ToolInstance


def query_knowledge_source_relations(
    keys: set[tuple[int, int]], tenant_id: str, known_roots: set[tuple[int, int]],
) -> dict[tuple[int, int], list[tuple[int, int | None]] | None]:
    """Read child bindings with the predicates of the single-Agent walk."""
    unknown = keys - known_roots
    with get_db_session() as session:
        existing = keys & known_roots
        if unknown:
            rows = session.execute(select(AgentInfo.agent_id, AgentInfo.version_no).where(
                tuple_(AgentInfo.agent_id, AgentInfo.version_no).in_(unknown),
                AgentInfo.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
                AgentInfo.delete_flag != "Y",
            ))
            existing.update((agent_id, version_no) for agent_id, version_no in rows)
        relations = {key: [] for key in existing}
        if existing:
            rows = session.execute(select(
                AgentRelation.parent_agent_id, AgentRelation.version_no,
                AgentRelation.selected_agent_id, AgentRelation.selected_agent_version_no,
            ).where(
                tuple_(AgentRelation.parent_agent_id, AgentRelation.version_no).in_(existing),
                AgentRelation.tenant_id == tenant_id,
                AgentRelation.delete_flag != "Y",
            ))
            for parent_id, version_no, child_id, pinned_version in rows:
                relations[parent_id, version_no].append((child_id, pinned_version))
        return {key: relations.get(key) for key in keys}


def query_knowledge_source_bindings(
    keys: set[tuple[int, int]], tenant_id: str,
) -> tuple[dict[tuple[int, int], list[dict]], dict[tuple[int, int], list[dict]]]:
    """Load enabled explicit tool and skill instances across the versioned graph."""
    with get_db_session() as session:
        grouped = []
        for model in (ToolInstance, SkillInstance):
            by_version = defaultdict(list)
            rows = session.scalars(select(model).where(
                tuple_(model.agent_id, model.version_no).in_(keys),
                model.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
                model.delete_flag != "Y",
                model.enabled.is_(True),
            ))
            for row in rows:
                by_version[row.agent_id, row.version_no].append(as_dict(row))
            grouped.append(by_version)
        tools, skills = grouped
        return tools, skills
