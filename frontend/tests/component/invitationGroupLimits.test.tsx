// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import InvitationList from "@/app/resource-manage/components/resources/InvitationList";

const fixtures = vi.hoisted(() => ({
  // The invitation limits two groups; the tests decide which of them still exist.
  invitation: {
    invitation_id: 1,
    invitation_code: "INVITE1",
    roles: ["USER"],
    capacity: 5,
    used_times: 0,
    status: "IN_USE",
    tenant_id: "tenant",
    group_ids: [3, 5],
    expiry_date: null,
  },
  tree: { flat: [], isSuccess: false, isLoading: false, isError: false } as {
    flat: { group_id: number; group_name: string }[];
    isSuccess: boolean;
    isLoading: boolean;
    isError: boolean;
  },
  updateInvitation: vi.fn(),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/hooks/invitation/useInvitationList", () => ({
  useInvitationList: () => ({
    data: { items: [fixtures.invitation], total: 1 },
    isLoading: false,
    refetch: vi.fn(),
  }),
}));
vi.mock("@/hooks/group/useGroupTree", () => ({
  useGroupTree: () => ({
    flat: fixtures.tree.flat,
    tree: [],
    byId: new Map(),
    isSuccess: fixtures.tree.isSuccess,
    isLoading: fixtures.tree.isLoading,
    isError: fixtures.tree.isError,
    refetch: vi.fn(),
  }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { roles: ["ADMIN"] },
    hasPermission: () => true,
  }),
}));
vi.mock("@/services/roleService", () => ({
  getRoleOptions: vi.fn(async () => [{ role_id: "USER" }]),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: vi.fn() }),
}));
vi.mock("@/services/invitationService", () => ({
  updateInvitation: fixtures.updateInvitation,
  createInvitation: vi.fn(),
  deleteInvitation: vi.fn(),
  checkInvitationCodeExists: vi.fn(async () => false),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  getTenantDefaultGroupId: vi.fn(async () => null),
}));

function useTree(state: typeof fixtures.tree) {
  fixtures.tree = state;
}

/** Open the editor of the invitation and confirm it without changing anything. */
async function saveUnchangedInvitation() {
  render(<InvitationList tenantId="tenant" />);
  fireEvent.click(screen.getByRole("button", { name: "common.edit" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.click(
    within(dialog).getByRole("button", { name: "common.confirm" })
  );
  await waitFor(() =>
    expect(fixtures.updateInvitation).toHaveBeenCalledTimes(1)
  );
  return { dialog, request: fixtures.updateInvitation.mock.calls[0][1] };
}

beforeEach(() => {
  vi.clearAllMocks();
});

it("keeps the group limits of an invitation when the group tree is still loading", async () => {
  useTree({ flat: [], isSuccess: false, isLoading: true, isError: false });

  const { request } = await saveUnchangedInvitation();

  // An empty tree is not evidence that the groups were deleted.
  expect(request.group_ids).toEqual([3, 5]);
});

it("keeps the group limits of an invitation when the group tree failed to load", async () => {
  useTree({ flat: [], isSuccess: false, isLoading: false, isError: true });

  const { dialog, request } = await saveUnchangedInvitation();

  expect(request.group_ids).toEqual([3, 5]);
  // The empty picker is explained instead of silently looking unrestricted.
  expect(
    within(dialog).getByText("tenantResources.invitation.loadGroupsFailed")
  ).toBeInTheDocument();
});

it("drops only the groups that no longer exist once the tree has loaded", async () => {
  useTree({
    flat: [{ group_id: 3, group_name: "内科" }],
    isSuccess: true,
    isLoading: false,
    isError: false,
  });

  const { dialog, request } = await saveUnchangedInvitation();

  expect(request.group_ids).toEqual([3]);
  expect(
    within(dialog).queryByText("tenantResources.invitation.loadGroupsFailed")
  ).toBeNull();
});

it("clears the group limits when the loaded tree confirms that none of them exist", async () => {
  useTree({ flat: [], isSuccess: true, isLoading: false, isError: false });

  const { request } = await saveUnchangedInvitation();

  // A successfully loaded empty tree means the tenant really has no groups.
  expect(request.group_ids).toEqual([]);
});
