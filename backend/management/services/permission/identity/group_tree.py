# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Pure helpers for the tenant group hierarchy.

Paths use the canonical slash-delimited form "/1/5/12/" (leading and trailing
slash) so prefix checks never confuse "/1/5/" with "/1/50/". This module has
no database or service dependencies and is shared by the service and DB layers.
"""

from typing import Any, Iterable, List, Mapping

# Maximum number of group levels per tenant, counting top-level groups as level 1.
MAX_GROUP_LEVEL = 5


def path_ids(group_path: str) -> List[int]:
    """Parse "/1/5/12/" into [1, 5, 12]; empty or missing paths yield []."""
    return [int(segment) for segment in (group_path or "").split("/") if segment]


def path_level(group_path: str) -> int:
    """Return the 1-based level of a group from its path; top level is 1."""
    return len(path_ids(group_path))


def is_descendant(candidate_path: str, ancestor_path: str) -> bool:
    """Whether candidate_path lies at or below ancestor_path (prefix check).

    A path is considered its own descendant so callers can reject moving a
    group under itself with the same check. Both inputs must be canonical.
    """
    if not candidate_path or not ancestor_path:
        return False
    return candidate_path.startswith(ancestor_path)


def _row_path(row: Any) -> str:
    """Read group_path from either a dict row or an ORM record."""
    if isinstance(row, Mapping):
        return row.get("group_path") or ""
    return getattr(row, "group_path", None) or ""


def subtree_max_depth(rows: Iterable[Any]) -> int:
    """Return the maximum path level among the given subtree rows.

    Rows may be dict records (as_dict output) or ORM objects. Empty input
    yields 0 so callers can treat a missing subtree as depth zero.
    """
    return max((path_level(_row_path(row)) for row in rows), default=0)
