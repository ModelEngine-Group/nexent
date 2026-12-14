// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { message } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import GroupMembersPanel from "@/app/resource-manage/components/resources/group-tree/GroupMembersPanel";
import type { Group } from "@/services/groupService";
import type { User } from "@/services/userService";

const { members, removeMembers, holders } = vi.hoisted(() => ({
  members: vi.fn(),
  removeMembers: vi.fn(),
  holders: { confirmation: undefined as unknown },
}));

/** What the panel hands to confirm(), reduced to what these tests read. */
interface Confirmation {
  title: string;
  onOk?: () => void | Promise<void>;
}

const VIEWED_GROUP: Group = {
  group_id: 7,
  group_name: "研发部",
  parent_group_id: null,
  group_path: "/7/",
};
const CHILD_GROUP: Group = {
  group_id: 8,
  group_name: "平台组",
  parent_group_id: 7,
  group_path: "/7/8/",
};

const user = (id: string, casName: string | null = null): User =>
  ({
    id,
    username: `${id}@test`,
    cas_username: casName,
    role: "USER",
    group_ids: [],
  }) as User;

// alice, bob and carol joined the viewed group; dave is only in the child.
const DIRECT_MEMBERS = [user("alice"), user("bob"), user("carol", "张三")];
const CHILD_MEMBERS = [user("dave")];

const translation = (key: string, options?: Record<string, unknown>) =>
  options ? `${key}${JSON.stringify(options)}` : key;

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translation }),
}));
vi.mock("@/hooks/user/useUserList", () => ({
  useUserList: () => ({ data: { users: [], total: 0 }, isLoading: false }),
}));
vi.mock("@/hooks/auth/useCasEnabled", () => ({ useCasEnabled: () => false }));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({
    confirm: vi.fn((options: Confirmation) => {
      holders.confirmation = options;
    }),
  }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { id: "viewer", authProvider: "local", roles: ["ADMIN"] },
  }),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  getGroupMembers: members,
  removeGroupMembers: removeMembers,
  addUserToGroups: vi.fn(async () => []),
  removeUserFromGroup: vi.fn(),
}));

function renderPanel() {
  return render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <GroupMembersPanel
        group={VIEWED_GROUP}
        tenantId="tenant"
        canManage
        flatGroups={[VIEWED_GROUP, CHILD_GROUP]}
        onChanged={vi.fn()}
      />
    </QueryClientProvider>
  );
}

function searchBox(): HTMLElement {
  return screen.getByPlaceholderText(
    "tenantResources.groups.searchEmailOrName"
  );
}

function confirmation(): Confirmation {
  if (!holders.confirmation) throw new Error("No confirmation was opened");
  return holders.confirmation as Confirmation;
}

beforeEach(() => {
  vi.clearAllMocks();
  holders.confirmation = undefined;
  vi.spyOn(message, "success").mockImplementation(() => undefined as never);
  vi.spyOn(message, "info").mockImplementation(() => undefined as never);
  vi.spyOn(message, "error").mockImplementation(() => undefined as never);
  members.mockImplementation(async (groupId: number) =>
    groupId === VIEWED_GROUP.group_id ? DIRECT_MEMBERS : CHILD_MEMBERS
  );
  removeMembers.mockImplementation(
    async (groupId: number, userIds: string[]) => ({
      group_id: groupId,
      removed_count: userIds.length,
      requested_count: userIds.length,
    })
  );
  window.localStorage.clear();
});

describe("member table search", () => {
  it("filters the subtree rows by email, case-insensitively", async () => {
    renderPanel();
    await screen.findAllByText("alice@test");
    // The unfiltered table lists the whole subtree, deduplicated.
    expect(screen.getByText("dave@test")).toBeInTheDocument();

    fireEvent.change(searchBox(), { target: { value: "ALICE" } });

    expect(screen.getByText("alice@test")).toBeInTheDocument();
    expect(screen.queryByText("bob@test")).toBeNull();
    expect(screen.queryByText("carol@test")).toBeNull();
    expect(screen.queryByText("dave@test")).toBeNull();
    expect(
      screen.getByText(
        translation("tenantResources.groups.memberTableTotal", { count: 1 })
      )
    ).toBeInTheDocument();
  });

  it("also matches the CAS name", async () => {
    renderPanel();
    await screen.findAllByText("alice@test");

    fireEvent.change(searchBox(), { target: { value: "张三" } });

    expect(screen.getByText("carol@test")).toBeInTheDocument();
    expect(screen.queryByText("alice@test")).toBeNull();
  });

  it("shows the search empty state when nothing matches", async () => {
    renderPanel();
    await screen.findAllByText("alice@test");

    fireEvent.change(searchBox(), { target: { value: "nobody" } });

    expect(
      screen.getByText("tenantResources.groups.noMemberSearchResults")
    ).toBeInTheDocument();
  });

  it("never batch-removes a row the search hides", async () => {
    renderPanel();
    await screen.findAllByText("alice@test");
    fireEvent.click(
      screen.getByRole("button", {
        name: "tenantResources.groups.memberBatchMode",
      })
    );
    const rowCheckboxes = await screen.findAllByRole("checkbox", {
      name: "Select row",
    });
    fireEvent.click(rowCheckboxes[0]);
    fireEvent.click(rowCheckboxes[1]);
    await screen.findByText(
      translation("tenantResources.groups.selectedMemberCount", { count: 2 })
    );

    // The search hides bob; the bar must only count the visible alice.
    fireEvent.change(searchBox(), { target: { value: "alice" } });
    await screen.findByText(
      translation("tenantResources.groups.selectedMemberCount", { count: 1 })
    );

    const removeButtons = screen.getAllByRole("button", {
      name: "tenantResources.groups.removeMember",
    });
    const batchRemoveButton = removeButtons.find((button) =>
      button.textContent?.includes("tenantResources.groups.removeMember")
    );
    if (!batchRemoveButton)
      throw new Error("The action bar has no remove button");
    fireEvent.click(batchRemoveButton);

    expect(confirmation().title).toBe(
      translation("tenantResources.groups.batchRemoveConfirm", {
        name: "研发部",
        count: 1,
      })
    );
    await confirmation().onOk?.();

    expect(removeMembers).toHaveBeenCalledTimes(1);
    expect(removeMembers.mock.calls[0][1]).toEqual(["alice"]);
  });
});
