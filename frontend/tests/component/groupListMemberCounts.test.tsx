// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import GroupList from "@/app/resource-manage/components/resources/GroupList";
import type { Group } from "@/services/groupService";
import type { User } from "@/services/userService";

const { members, grants } = vi.hoisted(() => ({
  members: vi.fn(),
  grants: vi.fn(),
}));

const PARENT: Group = {
  group_id: 7,
  group_name: "研发部",
  parent_group_id: null,
  group_path: "/7/",
  user_count: 2,
};
const CHILD: Group = {
  group_id: 8,
  group_name: "平台组",
  parent_group_id: 7,
  group_path: "/7/8/",
  user_count: 2,
};
const GROUPS = [PARENT, CHILD];

const member = (id: string): User =>
  ({
    id,
    username: `${id}@test`,
    cas_username: null,
    role: "USER",
    group_ids: [],
  }) as User;

// "a" and "b" joined the parent directly, "b" and "c" its child group. The
// same person in both is one member of the subtree.
const MEMBERS: Record<number, User[]> = {
  [PARENT.group_id]: [member("a"), member("b")],
  [CHILD.group_id]: [member("b"), member("c")],
};

// The key plus its interpolation values, so a count can be checked against
// the number the backend reported.
const translation = (key: string, options?: Record<string, unknown>) =>
  options ? `${key}${JSON.stringify(options)}` : key;

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translation }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: {
      id: "admin",
      tenantId: "tenant",
      authProvider: "local",
      roles: ["ADMIN"],
    },
  }),
}));
vi.mock("@/hooks/group/useGroupTree", () => ({
  useGroupTree: () => ({
    flat: GROUPS,
    // Siblings are assembled by group_id ascending under their parent.
    tree: [{ ...PARENT, children: [{ ...CHILD, children: [] }] }],
    byId: new Map(GROUPS.map((group) => [group.group_id, group])),
    data: GROUPS,
    isLoading: false,
    refetch: vi.fn(),
  }),
}));
vi.mock("@/hooks/auth/useCasEnabled", () => ({ useCasEnabled: () => false }));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  getGroupMembers: members,
}));
vi.mock("@/services/resourceGrantService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/resourceGrantService")>()),
  getGroupGrants: grants,
}));

function renderGroups() {
  return render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <GroupList tenantId="tenant" />
    </QueryClientProvider>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  members.mockImplementation(async (groupId: number) => MEMBERS[groupId] ?? []);
});

describe("member counts in the group header", () => {
  const metric = (key: string) =>
    screen.getByText(`tenantResources.groups.${key}`);
  const count = (value: number) =>
    translation("tenantResources.groups.memberCount", { count: value });

  it("shows the full path and counts each user once, preferring direct membership", async () => {
    renderGroups();
    await waitFor(() =>
      expect(metric("subtreeMembersLabel")).toHaveTextContent(count(3))
    );
    expect(metric("locationLabel:")).toHaveTextContent("研发部");
    const direct = metric("directMembersLabel");
    const descendants = metric("descendantMembersLabel");
    expect(direct).toHaveTextContent(count(2));
    expect(descendants).toHaveTextContent(count(1));
    expect(metric("subtreeMembersLabel")).toAppearBefore(direct);
    expect(direct).toAppearBefore(descendants);
    expect(descendants).toAppearBefore(metric("childGroupsLabel"));
    expect(
      screen.getByRole("tab", { name: /groups\.memberTab/ })
    ).toHaveTextContent(
      translation("tenantResources.groups.tabCount", { count: 3 })
    );
  });

  it("shows the full directory and zero subgroup members when switching to a leaf", async () => {
    renderGroups();
    await waitFor(() =>
      expect(metric("subtreeMembersLabel")).toHaveTextContent(count(3))
    );
    fireEvent.click(screen.getAllByText("平台组")[0]);
    expect(metric("locationLabel:")).toHaveTextContent("研发部 / 平台组");
    expect(metric("subtreeMembersLabel")).toHaveTextContent(count(2));
    expect(metric("directMembersLabel")).toHaveTextContent(count(2));
    expect(metric("descendantMembersLabel")).toHaveTextContent(count(0));
    expect(
      screen.getByText(
        translation("tenantResources.groups.levelTag", { level: 2 })
      )
    ).toBeInTheDocument();
  });

  it("keeps the direct count when a child fails, without showing partial totals", async () => {
    members.mockImplementation(async (groupId: number) => {
      if (groupId === CHILD.group_id) throw new Error("unavailable");
      return MEMBERS[groupId];
    });
    renderGroups();
    await screen.findByText("tenantResources.groups.subtreePartialFailed");
    expect(metric("subtreeMembersLabel")).toHaveTextContent("—");
    expect(metric("directMembersLabel")).toHaveTextContent(count(2));
    expect(metric("descendantMembersLabel")).toHaveTextContent("—");
  });

  it("updates the grant count on refresh and group switch while keeping the member totals separate", async () => {
    const grant = {
      resource_type: "agent",
      resource_id: "1",
      resource_name: "Helper",
      action: "view",
    };
    grants
      .mockResolvedValueOnce([grant])
      .mockResolvedValueOnce([
        grant,
        { ...grant, resource_id: "2", resource_name: "Second" },
      ])
      .mockResolvedValue([]);
    renderGroups();
    const tab = screen.getByRole("tab", { name: /groups\.grantTab/ });
    const tabCount = (value: number) =>
      translation("tenantResources.groups.tabCount", { count: value });
    expect(grants).not.toHaveBeenCalled();
    fireEvent.click(tab);
    await waitFor(() => expect(tab).toHaveTextContent(tabCount(1)));
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.groups.refresh" })
    );
    await waitFor(() => expect(tab).toHaveTextContent(tabCount(2)));
    expect(metric("subtreeMembersLabel")).toHaveTextContent(count(3));
    fireEvent.click(screen.getAllByText("平台组")[0]);
    await waitFor(() => expect(tab).toHaveTextContent(tabCount(0)));
    expect(metric("subtreeMembersLabel")).toHaveTextContent(count(2));
    expect(grants).toHaveBeenLastCalledWith("tenant", CHILD.group_id);
  });
});
