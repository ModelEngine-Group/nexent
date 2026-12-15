// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import GroupList from "@/app/resource-manage/components/resources/GroupList";
import type { Group } from "@/services/groupService";
import type { User } from "@/services/userService";

const { members } = vi.hoisted(() => ({ members: vi.fn() }));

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
  it("states the direct members and the members of the whole subtree", async () => {
    renderGroups();

    // The table below lists the members of the group and of its child groups;
    // the header names both scopes so its numbers can be matched to it.
    expect(
      await screen.findByText(
        "tenantResources.groups.subtreeMembersLabelPrefix"
      )
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(
        screen.getByText(
          translation("tenantResources.groups.memberCount", { count: 3 })
        )
      ).toBeInTheDocument()
    );
    expect(
      screen.getByText(
        translation("tenantResources.groups.memberCount", { count: 2 })
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText("tenantResources.groups.memberTab")
    ).toBeInTheDocument();
  });

  it("does not repeat the direct count for a group without child groups", async () => {
    renderGroups();
    // Select the child group in the tree. The tree comes first in the
    // document; the member table below repeats the name as a group tag.
    fireEvent.click((await screen.findAllByText("平台组"))[0]);

    await waitFor(() =>
      expect(
        screen.getByText(
          translation("tenantResources.groups.memberCount", { count: 2 })
        )
      ).toBeInTheDocument()
    );
    // Its subtree is the group itself, so the direct count is the total.
    expect(
      screen.queryByText("tenantResources.groups.subtreeMembersLabelPrefix")
    ).toBeNull();
  });

  it("never shows the count of the previously selected group", async () => {
    renderGroups();
    await screen.findByText("tenantResources.groups.subtreeMembersLabelPrefix");
    // The child has no child groups of its own: its number must not be the
    // parent's once the selection moves on.
    fireEvent.click(screen.getAllByText("平台组")[0]);

    await waitFor(() =>
      expect(
        screen.queryByText("tenantResources.groups.subtreeMembersLabelPrefix")
      ).toBeNull()
    );
  });
});
