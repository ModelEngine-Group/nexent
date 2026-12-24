# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Per-role page visibility. A hidden tab never revokes a resource grant."""

from collections import defaultdict


HIDDEN_TAB = "HIDDEN_TAB"

# An additional role must grant both the parent route and the relevant
# action before it can make an explicitly hidden tab visible again.
_TAB_GRANTS = {
    "resource.users": {"user:view"},
    "resource.groups": {"group:view"},
    "resource.models": {"model:view"},
    "resource.knowledge": {"kb:view"},
    "resource.agents": {"agent:view"},
    "resource.memory": {"mem.tenant:view"},
    "resource.mcp": {"mcp:view", "mcp_market:view"},
    "resource.skills": {"skill:view", "skill_market:view"},
    "resource.tags": {"tag_library:view"},
    "resource.invitations": {"tenant.invite:view"},
    "resource.apiKeys": {"api_key:view"},
    "repository.agent": {"agent_market:view"},
    "repository.mcp": {"mcp:view", "mcp_market:view"},
    "repository.skill": {"skill:view", "skill_market:view"},
    "repository.review": {
        f"{kind}_market:{action}"
        for kind in ("agent", "mcp", "skill")
        for action in ("view", "create", "edit", "audit", "full_scope")
    },
}
HIDEABLE_TABS = frozenset(_TAB_GRANTS)


def effective_hidden_tabs(rows: list[dict]) -> list[str]:
    """Merge visibility without turning one role's preferences into a veto."""
    if not any(row.get("permission_type") == HIDDEN_TAB for row in rows):
        return []
    points = defaultdict(set)
    routes = defaultdict(set)
    hidden = defaultdict(set)
    for row in rows:
        role = row.get("user_role")
        kind = row.get("permission_type")
        value = row.get("permission_subtype")
        if row.get("permission_category") == "RESOURCE":
            points[role].add(f"{kind}:{value}".lower())
        elif kind == "LEFT_NAV_MENU":
            routes[role].add(value)
        elif kind == HIDDEN_TAB and value in HIDEABLE_TABS:
            hidden[role].add(value)

    result = set().union(*hidden.values())
    for tab in tuple(result):
        route = "/resource-manage" if tab.startswith("resource.") else "/resource-space"
        if any(
            route in menus and tab not in hidden[role] and points[role] & _TAB_GRANTS[tab]
            for role, menus in routes.items()
        ):
            result.remove(tab)
    return sorted(result)
