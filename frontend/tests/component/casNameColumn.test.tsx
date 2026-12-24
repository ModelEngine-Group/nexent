// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import GroupMembersPanel from "@/app/resource-manage/components/resources/group-tree/GroupMembersPanel";
import GroupCreateDrawer from "@/app/resource-manage/components/resources/group-tree/GroupCreateDrawer";
import type { Group } from "@/services/groupService";
import type { User } from "@/services/userService";

const { getConfig, members } = vi.hoisted(() => ({
  getConfig: vi.fn(),
  members: vi.fn(),
}));

const VIEWED_GROUP: Group = {
  group_id: 7,
  group_name: "研发部",
  parent_group_id: null,
  group_path: "/7/",
};
// "a" is a member of the viewed group; "b" is offered by the add-member
// dialog, which hides the users who already belong to the target group.
const PERSON = (id: string, name: string): User =>
  ({
    id,
    username: `${id}@test`,
    cas_username: name,
    role: "USER",
    group_ids: [7],
  }) as User;
const PEOPLE: User[] = [PERSON("a", "张三"), PERSON("b", "李四")];
const NAME_HEADER = "tenantResources.groups.memberName";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/services/casService", () => ({
  casService: { getConfig },
}));
vi.mock("@/hooks/user/useUserList", () => ({
  useUserList: () => ({
    data: { users: PEOPLE, total: PEOPLE.length },
    isLoading: false,
  }),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: vi.fn() }),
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
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  getGroupMembers: members,
  addUserToGroups: vi.fn(async () => []),
  removeGroupMembers: vi.fn(),
  removeUserFromGroup: vi.fn(),
  createGroup: vi.fn(),
}));

function casEnabled(enabled: boolean) {
  getConfig.mockResolvedValue({
    enabled,
    login_mode: enabled ? "button" : "disabled",
  });
}

function renderPanel() {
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
        onChanged={vi.fn()}
      />
    </QueryClientProvider>
  );
}

/**
 * Wait until the member table has drawn its rows, so a missing header is a
 * decision and not a delay. The rows are recognised by their email: the CAS
 * name itself is shown only to a viewer who signed in through CAS, while the
 * column depends on the deployment, which is what these tests are about.
 */
async function memberTable() {
  await screen.findByText("a@test");
  return screen.getAllByRole("table")[0];
}

beforeEach(() => {
  vi.clearAllMocks();
  members.mockResolvedValue([PEOPLE[0]]);
});

describe("the Name column of user tables", () => {
  it("is shown when CAS sign-in is enabled", async () => {
    casEnabled(true);
    renderPanel();

    // The header renders twice: the visible th and antd's hidden width-measure
    // copy, so assert at least one rather than a single match.
    expect(
      within(await memberTable()).getAllByText(NAME_HEADER).length
    ).toBeGreaterThan(0);
  });

  it("is hidden from the member table when CAS sign-in is disabled", async () => {
    // Without CAS no user has a CAS name, so the column would show a
    // placeholder in every row.
    casEnabled(false);
    renderPanel();

    expect(within(await memberTable()).queryByText(NAME_HEADER)).toBeNull();
  });

  it("follows the same rule in the add-member dialog", async () => {
    casEnabled(false);
    renderPanel();
    await memberTable();
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.groups.addMember" })
    );
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("b@test");

    expect(within(dialog).queryByText(NAME_HEADER)).toBeNull();
  });

  it("is shown in the add-member dialog when CAS sign-in is enabled", async () => {
    casEnabled(true);
    renderPanel();
    await waitFor(() =>
      expect(
        within(screen.getAllByRole("table")[0]).getAllByText(NAME_HEADER).length
      ).toBeGreaterThan(0)
    );
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.groups.addMember" })
    );
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("b@test");

    expect(
      within(dialog).getAllByText(NAME_HEADER).length
    ).toBeGreaterThan(0);
  });

  it("follows the same rule in the group creation drawer", async () => {
    casEnabled(false);
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <GroupCreateDrawer
          open
          tenantId="tenant"
          parentGroupId={null}
          groups={[]}
          onClose={vi.fn()}
          onCreated={vi.fn()}
        />
      </QueryClientProvider>
    );
    const drawer = await screen.findByRole("dialog");
    // The user table belongs to the second step, which the drawer already
    // keeps in the document while the first step is shown.
    await within(drawer).findByText("a@test");

    expect(within(drawer).queryByText(NAME_HEADER)).toBeNull();
  });
});
