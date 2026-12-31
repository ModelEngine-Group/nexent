// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  RESOURCE_REPOSITORY_TABS,
  RESOURCE_TYPES,
} from "@/const/resourceRepository";

type Can = (permission: string) => boolean;

interface ManagementContext {
  enableAidpKnowledge: boolean;
  enableInvitation: boolean;
  isSpeedMode: boolean;
  tenantAdmin: boolean;
  ownTenant: boolean;
  hiddenTabs?: readonly string[];
}

// Both the live page and the role preview use this order and these labels.
export function getManagementTabs(can: Can, context: ManagementContext) {
  const {
    enableAidpKnowledge,
    enableInvitation,
    isSpeedMode,
    tenantAdmin,
    ownTenant,
  } = context;
  const tabs = [
    {
      key: "users",
      label: "tenantResources.tabs.users",
      visible: can("user:view"),
    },
    // Identity administration reads best as people -> roles -> organization:
    // roles define what users can do, groups organize them afterwards.
    {
      key: "roles",
      label: "tenantResources.tabs.roles",
      visible: tenantAdmin || isSpeedMode,
    },
    {
      key: "groups",
      label: "tenantResources.tabs.groups",
      visible: can("group:view"),
    },
    {
      key: "models",
      label: "tenantResources.tabs.models",
      visible: can("model:view"),
    },
    {
      key: "knowledge",
      label: "tenantResources.tabs.knowledge",
      visible: !enableAidpKnowledge && can("kb:view"),
    },
    {
      key: "agents",
      label: "tenantResources.tabs.agents",
      visible: can("agent:view"),
    },
    {
      key: "resource-configuration",
      label: "resourceDenylist.configurationTab",
      visible: ownTenant && tenantAdmin,
    },
    {
      key: "memory",
      label: "tenantResources.tabs.memory",
      visible: ownTenant && can("mem.tenant:view"),
    },
    {
      key: "mcp",
      label: "tenantResources.tabs.mcp",
      visible: can("mcp:view") || can("mcp_market:view"),
    },
    {
      key: "skills",
      label: "tenantResources.tabs.skills",
      visible: can("skill:view") || can("skill_market:view"),
    },
    {
      key: "tags",
      label: "tenantResources.tabs.tags",
      visible: can("tag_library:view"),
    },
    {
      key: "invitations",
      label: "tenantResources.invitation.tab",
      visible: enableInvitation && can("tenant.invite:view"),
    },
    {
      key: "apiKeys",
      label: "tenantResources.tabs.apiKeys",
      visible: can("api_key:view"),
    },
  ] as const;
  return tabs.filter(
    (tab) => tab.visible && !context.hiddenTabs?.includes("resource." + tab.key)
  );
}

export function getRepositoryTabAccess(
  can: Can,
  hiddenTabs?: readonly string[]
) {
  const canBrowse = (tab: string) => can(`${tab}_market:view`);
  const canOpenMine = (tab: string) =>
    (tab === "mcp" || tab === "skill") && can(`${tab}:view`);
  const canReview = RESOURCE_TYPES.some((kind) =>
    ["view", "create", "edit", "audit", "full_scope"].some((action) =>
      can(`${kind}_market:${action}`)
    )
  );
  const availableTabs = RESOURCE_REPOSITORY_TABS.filter(
    (tab) =>
      !hiddenTabs?.includes("repository." + tab) &&
      (tab === "review" ? canReview : canBrowse(tab) || canOpenMine(tab))
  );
  return { availableTabs, canBrowse, canOpenMine };
}

// The stored parent remains enabled when the last tab is hidden so that
// restoring a child can bring it back without losing the other preferences.
export function filterEmptyTabRoutes(
  routes: string[],
  can: Can,
  context: ManagementContext
) {
  const hidden = context.hiddenTabs;
  if (!hidden?.length) return routes;
  return routes.filter((route) => {
    if (
      route === "/resource-manage" &&
      hidden.some((key) => key.startsWith("resource."))
    ) {
      return getManagementTabs(can, context).length > 0;
    }
    if (
      route === "/resource-space" &&
      hidden.some((key) => key.startsWith("repository."))
    ) {
      return getRepositoryTabAccess(can, hidden).availableTabs.length > 0;
    }
    return true;
  });
}
