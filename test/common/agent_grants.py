# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Serve Agent grants in unit tests without the RBAC cache or the grant table.

The real resolver of ``permission.authorization.agent_debug`` stays in play: the
creator rule, the full-scope rule, built-in Agents, the asset rule and
``permission.authorization.grants.resolve_access`` all run unchanged. Only the storage reads
behind them are replaced by an in-memory table.
"""

from permission.authorization import agent_debug as agent_debug_access
from test.common.grant_table import InMemoryGrants


class AgentGrants(InMemoryGrants):
    """In-memory stand-in for the grant table behind the Agent resolver."""

    def __init__(self, mocker, *, full_scope_roles=("ADMIN", "SU")):
        """``full_scope_roles=None`` keeps the real full-scope lookup in play."""
        super().__init__(mocker, agent_debug_access, full_scope_roles=full_scope_roles)
