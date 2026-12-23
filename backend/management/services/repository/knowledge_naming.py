# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from management.utils.copy_naming import copy_name_candidates

if TYPE_CHECKING:
    from contracts.agent.requests import KnowledgeBaseSeed


_MAX_KNOWLEDGE_NAME_LENGTH = 100


def plan_official_knowledge_base_names(
    knowledge_bases: Sequence["KnowledgeBaseSeed"],
    tenant_id: str,
    get_record: Callable[[dict[str, str]], dict[str, Any] | None],
    *,
    language: str,
) -> dict[str, tuple[dict[str, Any] | None, str | None]]:
    """Look up original knowledge bases and reserve copy names in bundle order."""
    reserved_names = {kb.display_name or kb.logical_index_name for kb in knowledge_bases}
    plan = {}
    for kb in knowledge_bases:
        name = kb.display_name or kb.logical_index_name
        existing = get_record({"knowledge_name": name, "tenant_id": tenant_id})
        suggestion = None
        if existing:
            suggestion = next(
                candidate
                for candidate in copy_name_candidates(
                    name, language=language, max_length=_MAX_KNOWLEDGE_NAME_LENGTH
                )
                if candidate not in reserved_names
                and not get_record({"knowledge_name": candidate, "tenant_id": tenant_id})
            )
            reserved_names.add(suggestion)
        plan[kb.logical_index_name] = (existing, suggestion)
    return plan
