# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Serve skill grants in unit tests without the RBAC cache or the grant table.

The real resolver of ``infrastructure.skill_access`` stays in play: the creator
rule, the full-scope rule, the official-skill rule and
``permission.authorization.grants.resolve_access`` all run unchanged. Only the storage reads
behind them are replaced by an in-memory table.
"""

from infrastructure import skill_access
from test.common.grant_table import InMemoryGrants


class SkillGrants(InMemoryGrants):
    """In-memory stand-in for the grant table behind the skill resolver."""

    def __init__(self, mocker, *, full_scope_roles=("ADMIN", "SU")):
        """``full_scope_roles=None`` keeps the real full-scope lookup in play."""
        super().__init__(mocker, skill_access, full_scope_roles=full_scope_roles)
