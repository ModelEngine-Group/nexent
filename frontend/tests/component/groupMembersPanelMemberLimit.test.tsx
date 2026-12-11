// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { message } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import GroupMembersPanel from "@/app/resource-manage/components/resources/group-tree/GroupMembersPanel";
import type { Group } from "@/services/groupService";
import type { User } from "@/services/userService";

const { members, addUsers } = vi.hoisted(() => ({
  members: vi.fn(),
  addUsers: vi.fn(),
}));

const VIEWED_GROUP: Group = {
  group_id: 7,
  group_name: "研发部",
  parent_group_id: null,
  group_path: "/7/",
};
// Users the add-member dialog offers; none of them is a member yet.
const CANDIDATES = ["a", "b"].map((id) => ({
  id,
  username: `${id}@test`,
  cas_username: null,
  role: "USER",
  group_ids: [],
})) as User[];

const FULL_GROUP_ROW = {
  group_id: 7,
  user_id: "a",
  error: "Group member limit reached: maximum 3 members per group",
  code: "120104",
  details: {
    resource: "group_members",
    scope: "group",
    limit: 3,
    current_count: 3,
  },
};

// The key plus its interpolation values, so a message can be checked for the
// limit the backend reported.
const translation = (key: string, options?: Record<string, unknown>) =>
  options ? `${key}${JSON.stringify(options)}` : key;

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translation }),
}));
vi.mock("@/hooks/user/useUserList", () => ({
  useUserList: () => ({
    data: { users: CANDIDATES, total: CANDIDATES.length },
    isLoading: false,
  }),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: vi.fn() }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { id: "admin", authProvider: "cas", roles: ["ADMIN"] },
  }),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  getGroupMembers: members,
  addUserToGroups: addUsers,
  removeGroupMembers: vi.fn(),
  removeUserFromGroup: vi.fn(),
}));

/** Open the add-member dialog and confirm it with the first candidate selected. */
async function addFirstCandidate() {
  const onChanged = vi.fn();
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <GroupMembersPanel
        group={VIEWED_GROUP}
        tenantId="tenant"
        canManage
        flatGroups={[VIEWED_GROUP]}
        onChanged={onChanged}
      />
    </QueryClientProvider>
  );
  await waitFor(() => expect(members).toHaveBeenCalled());
  fireEvent.click(
    screen.getByRole("button", { name: "tenantResources.groups.addMember" })
  );
  const dialog = await screen.findByRole("dialog");
  // The picker lists the candidates once its data has settled.
  await within(dialog).findByText("a@test");
  fireEvent.click(
    within(dialog).getAllByRole("checkbox", { name: "Select row" })[0]
  );
  fireEvent.click(
    within(dialog).getByRole("button", { name: "common.confirm" })
  );
  await waitFor(() => expect(addUsers).toHaveBeenCalled());
  return onChanged;
}

beforeEach(() => {
  vi.clearAllMocks();
  // The real antd messages would open a container in the document; the
  // component's calls are recorded instead of being shown.
  vi.spyOn(message, "success").mockImplementation(() => undefined as never);
  vi.spyOn(message, "warning").mockImplementation(() => undefined as never);
  vi.spyOn(message, "error").mockImplementation(() => undefined as never);
  members.mockResolvedValue([]);
});

describe("adding members to a group that is full", () => {
  it("names the member limit instead of only counting a failed addition", async () => {
    // The batch endpoint answers 200 with one failed row per group. A full
    // group carries the structured limit on its row, which the panel turns
    // into the localized message for that limit.
    addUsers.mockResolvedValue([FULL_GROUP_ROW]);
    const onChanged = await addFirstCandidate();

    expect(addUsers).toHaveBeenCalledWith("a", [VIEWED_GROUP.group_id]);
    expect(message.error).toHaveBeenLastCalledWith(
      translation("tenantResources.limit.groupMembers", { limit: 3 })
    );
    expect(message.warning).not.toHaveBeenCalled();
    expect(message.success).not.toHaveBeenCalled();
    // The other additions of the same request, if any, were applied, so the
    // member list is read again.
    expect(onChanged).toHaveBeenCalled();
  });

  it("keeps the failed count for a failure that is not the member limit", async () => {
    addUsers.mockResolvedValue([
      { group_id: 7, user_id: "a", error: "Group 7 not found" },
    ]);
    await addFirstCandidate();

    expect(message.warning).toHaveBeenLastCalledWith(
      translation("tenantResources.groups.batchAddPartialFailed", { count: 1 })
    );
    expect(message.error).not.toHaveBeenCalled();
  });

  it("reports success when every addition was applied", async () => {
    addUsers.mockResolvedValue([
      { group_id: 7, user_id: "a", group_user_id: 1, already_member: false },
    ]);
    const onChanged = await addFirstCandidate();

    expect(message.success).toHaveBeenLastCalledWith(
      translation("tenantResources.groups.updated")
    );
    expect(message.error).not.toHaveBeenCalled();
    expect(message.warning).not.toHaveBeenCalled();
    expect(onChanged).toHaveBeenCalled();
  });
});
