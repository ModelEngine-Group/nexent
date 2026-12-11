// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { message } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import GroupMembersPanel from "@/app/resource-manage/components/resources/group-tree/GroupMembersPanel";
import type { Group } from "@/services/groupService";
import type { User } from "@/services/userService";
import { fetchWithAuth } from "@/lib/auth";

const { members, removeMembers, updateMembers, holders } = vi.hoisted(() => ({
  members: vi.fn(),
  removeMembers: vi.fn(),
  updateMembers: vi.fn(),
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
// Three direct members of the viewed group. The batch remove selects "a" and
// "b"; "c" is the member that must stay.
const DIRECT_MEMBERS = ["a", "b", "c"].map((id) => ({
  id,
  username: `${id}@test`,
  cas_username: null,
  role: "USER",
  group_ids: [7],
})) as User[];

// The key plus its interpolation values, so a message can be checked for the
// count the backend reported.
const translation = (key: string, options?: Record<string, unknown>) =>
  options ? `${key}${JSON.stringify(options)}` : key;

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translation }),
}));
vi.mock("@/hooks/user/useUserList", () => ({
  useUserList: () => ({
    data: { users: DIRECT_MEMBERS, total: DIRECT_MEMBERS.length },
    isLoading: false,
  }),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({
    confirm: vi.fn((options: Confirmation) => {
      holders.confirmation = options;
    }),
  }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { id: "viewer", authProvider: "cas", roles: ["ADMIN"] },
  }),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  getGroupMembers: members,
  removeGroupMembers: removeMembers,
  // The whole-list replacement that the batch remove used to go through.
  updateGroupMembers: updateMembers,
  addUserToGroups: vi.fn(async () => []),
  removeUserFromGroup: vi.fn(),
}));
// Only the request function is replaced. The panel reads getRoleColor from
// the same module, so the rest of it stays real.
vi.mock("@/lib/auth", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth")>()),
  fetchWithAuth: vi.fn(),
}));

const request = vi.mocked(fetchWithAuth);

async function openBatchModeWithTwoMembersSelected() {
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
  await screen.findAllByText("a@test");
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
  // Two kinds of button carry this name: one per row, and the single one in
  // the action bar, which is the only one with a text label.
  const removeButtons = screen.getAllByRole("button", {
    name: "tenantResources.groups.removeMember",
  });
  const batchRemoveButton = removeButtons.find((button) =>
    button.textContent?.includes("tenantResources.groups.removeMember")
  );
  if (!batchRemoveButton)
    throw new Error("The action bar has no remove button");
  fireEvent.click(batchRemoveButton);
  return onChanged;
}

function confirmation(): Confirmation {
  if (!holders.confirmation) throw new Error("No confirmation was opened");
  return holders.confirmation as Confirmation;
}

function removedUserIds(): string[] {
  const call = removeMembers.mock.calls.at(-1);
  if (!call) throw new Error("No batch removal was requested");
  return [...call[1]].sort();
}

beforeEach(() => {
  vi.clearAllMocks();
  holders.confirmation = undefined;
  // The real antd messages would open a container in the document; the
  // component's calls are recorded instead of being shown.
  vi.spyOn(message, "success").mockImplementation(() => undefined as never);
  vi.spyOn(message, "info").mockImplementation(() => undefined as never);
  vi.spyOn(message, "error").mockImplementation(() => undefined as never);
  members.mockImplementation(async (groupId: number) =>
    groupId === VIEWED_GROUP.group_id ? DIRECT_MEMBERS : []
  );
  removeMembers.mockImplementation(
    async (groupId: number, userIds: string[]) => ({
      group_id: groupId,
      removed_count: userIds.length,
      requested_count: userIds.length,
    })
  );
});

describe("batch remove of group members", () => {
  it("submits the selected members, not the rest of the list it displayed", async () => {
    // The table is a snapshot. Sending everyone who is not selected would
    // make the backend replace the whole member list with that snapshot: a
    // member added by someone else since then would be removed, and one
    // removed by someone else would be added back.
    const onChanged = await openBatchModeWithTwoMembersSelected();

    expect(confirmation().title).toBe(
      translation("tenantResources.groups.batchRemoveConfirm", {
        name: "研发部",
        count: 2,
      })
    );
    await confirmation().onOk?.();

    // Exactly the two selected IDs, and not ["c"], the member left in the table.
    expect(removeMembers).toHaveBeenCalledTimes(1);
    expect(removeMembers.mock.calls[0][0]).toBe(VIEWED_GROUP.group_id);
    expect(removedUserIds()).toEqual(["a", "b"]);
    expect(updateMembers).not.toHaveBeenCalled();
    expect(message.success).toHaveBeenLastCalledWith(
      translation("tenantResources.groups.batchRemoveDone", { count: 2 })
    );
    expect(onChanged).toHaveBeenCalled();
    // The members are read again from the backend rather than assumed.
    await waitFor(() =>
      expect(
        members.mock.calls.filter(
          ([groupId]) => groupId === VIEWED_GROUP.group_id
        ).length
      ).toBeGreaterThan(1)
    );
  });

  it("reports how many members the backend removed, not how many were selected", async () => {
    // "b" was removed by someone else before the request arrived, so only
    // "a" is removed now. The message must not claim two, and "b" is not
    // put back.
    removeMembers.mockImplementation(async (groupId: number) => ({
      group_id: groupId,
      removed_count: 1,
      requested_count: 2,
    }));
    await openBatchModeWithTwoMembersSelected();

    await confirmation().onOk?.();

    expect(message.success).not.toHaveBeenCalled();
    expect(message.info).toHaveBeenLastCalledWith(
      translation("tenantResources.groups.batchRemovePartiallyDone", {
        removed: 1,
        skipped: 1,
      })
    );
    expect(updateMembers).not.toHaveBeenCalled();
  });

  it("keeps the selection and reports the failure when the request fails", async () => {
    removeMembers.mockRejectedValue(new Error("removal rejected"));
    const onChanged = await openBatchModeWithTwoMembersSelected();

    await confirmation().onOk?.();

    expect(message.error).toHaveBeenLastCalledWith("removal rejected");
    expect(message.success).not.toHaveBeenCalled();
    expect(onChanged).not.toHaveBeenCalled();
    expect(
      screen.getByText(
        translation("tenantResources.groups.selectedMemberCount", { count: 2 })
      )
    ).toBeInTheDocument();
  });
});

describe("removeGroupMembers", () => {
  it("posts the selected user IDs to the batch removal route", async () => {
    // The service module is replaced for the panel above; the request
    // contract belongs to the real function.
    const { removeGroupMembers } = await vi.importActual<
      typeof import("@/services/groupService")
    >("@/services/groupService");
    const data = { group_id: 7, removed_count: 1, requested_count: 2 };
    request.mockResolvedValue(
      new Response(
        JSON.stringify({ data, message: "Group members removed successfully" })
      )
    );

    const result = await removeGroupMembers(7, ["a", "b"]);

    expect(result).toEqual(data);
    expect(request).toHaveBeenCalledTimes(1);
    const [url, options] = request.mock.calls[0];
    expect(url).toMatch(/\/api\/groups\/7\/members\/batch\/delete$/);
    expect(options?.method).toBe("POST");
    expect(JSON.parse(String(options?.body))).toEqual({ user_ids: ["a", "b"] });
  });
});
