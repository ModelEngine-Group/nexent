// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { ReactElement } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/services/api";
import { roleLabelKey } from "@/lib/roles";
import { ASSET_OWNER_TENANT_ID, DEFAULT_TENANT_ID } from "@/const/auth";
import UserList from "../../app/[locale]/resource-manage/components/resources/UserList";
import UserImportDrawer from "../../app/[locale]/resource-manage/components/resources/UserImportDrawer";
import GroupList from "../../app/[locale]/resource-manage/components/resources/GroupList";
import ApiKeyList from "../../app/[locale]/resource-manage/components/resources/ApiKeyList";

// JSDOM does not implement native element scrolling used by the table ref.
if (!HTMLElement.prototype.scrollTo) {
  HTMLElement.prototype.scrollTo = function (
    this: HTMLElement,
    xOrOptions?: number | ScrollToOptions,
    y?: number
  ) {
    this.scrollTop =
      (typeof xOrOptions === "number" ? y : xOrOptions?.top) ?? 0;
  };
}

const fixtures = vi.hoisted(() => ({
  provider: "cas",
  userList: vi.fn(),
  confirm: vi.fn(),
  updateUser: vi.fn(),
  updateGroup: vi.fn(),
  updateMembers: vi.fn(),
  previewDeletion: vi.fn(),
  deleteUsers: vi.fn(),
  previewImport: vi.fn(),
  getRoleOptions: vi.fn().mockResolvedValue([]),
  executeImport: vi.fn(),
  downloadImport: vi.fn(),
  verifyReset: vi.fn(),
  generateReset: vi.fn(),
  completeReset: vi.fn(),
  addUser: vi.fn(),
  addUsers: vi.fn(),
  getGroupGrants: vi.fn(async () => [
    {
      resource_type: "kb",
      resource_id: "handbook",
      resource_name: "Handbook",
      action: "view",
    },
  ]),
  refetch: vi.fn(),
  authRefetch: vi.fn(async () => undefined),
  viewerId: "viewer",
  viewerRole: "ADMIN",
  userTotal: 2,
  users: [
    {
      id: "a",
      username: "a@test",
      display_name: "本地用户名",
      cas_username: "同名用户",
      role: "USER",
      group_names: [],
      group_ids: [],
    },
    {
      id: "b",
      username: "b@test",
      cas_username: "同名用户",
      role: "USER",
      group_names: [],
      group_ids: [],
    },
  ],
}));
// These scenarios run in a CAS deployment, which is what decides whether the
// tables of the group pages carry a "Name" column at all.
vi.mock("@/services/casService", () => ({
  casService: {
    getConfig: vi.fn(async () => ({ enabled: true, login_mode: "button" })),
  },
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: {
      id: fixtures.viewerId,
      authProvider: fixtures.provider,
      role: fixtures.viewerRole,
      tenantId: "tenant",
      roles: [fixtures.viewerRole],
    },
    refetch: fixtures.authRefetch,
  }),
}));
vi.mock("react-i18next", () => ({
  Trans: ({ i18nKey }: { i18nKey: string }) => i18nKey,
  useTranslation: () => ({
    t: (
      key: string,
      values?: {
        name?: string;
        count?: number;
        owners?: number;
        total?: number;
        limit?: number;
      }
    ) =>
      [
        key,
        values?.name,
        values?.count,
        values?.owners,
        values?.total,
        values?.limit,
      ]
        .filter((value) => value !== undefined)
        .join(":"),
  }),
}));
vi.mock("@/hooks/user/useUserList", () => ({
  useUserList: (...args: unknown[]) => {
    fixtures.userList(...args);
    return {
      data: { users: fixtures.users, total: fixtures.userTotal },
      isLoading: false,
      refetch: fixtures.refetch,
    };
  },
}));
vi.mock("@/hooks/group/useGroupList", () => ({
  useGroupList: () => ({
    data: {
      groups: [
        {
          group_id: 7,
          group_name: "Team",
          group_description: "Description",
          user_count: 1,
        },
      ],
      total: 1,
    },
    isLoading: false,
    refetch: fixtures.refetch,
  }),
}));
vi.mock("@/hooks/group/useGroupTree", () => {
  const group = {
    group_id: 7,
    group_name: "Team",
    group_description: "Description",
    user_count: 1,
    parent_group_id: null,
    group_path: "/7/",
  };
  const flat = [group];
  const value = {
    flat,
    tree: [{ ...group, children: [] }],
    byId: new Map([[group.group_id, group]]),
    data: flat,
    isLoading: false,
    refetch: vi.fn(),
  };
  return { useGroupTree: () => value };
});
vi.mock("@/hooks/user/useApiKeyList", () => ({
  useApiKeyList: () => ({
    data: {
      items: [
        {
          token_id: 1,
          user_id: "a",
          access_key: "test-key",
          owner_email: "a@test",
          owner_cas_username: "owner",
          creator_email: "b@test",
          creator_cas_username: "creator",
          total_usage_count: 0,
        },
      ],
      total: 1,
    },
    isLoading: false,
    refetch: fixtures.refetch,
  }),
}));
vi.mock("@/services/apiKeyService", () => ({
  refreshTenantApiKey: vi.fn(),
  revokeTenantApiKeys: vi.fn(),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({ confirm: fixtures.confirm }),
}));
vi.mock("@/services/roleService", () => ({
  getRoleOptions: fixtures.getRoleOptions,
}));
vi.mock("@/services/userService", () => ({
  updateUser: fixtures.updateUser,
  getAssignableRoles: vi.fn(async () => ({
    grantable_roles: ["ADMIN", "DEV", "USER", "OPS"],
    revocable_roles: ["ADMIN", "DEV", "USER", "OPS"],
    locked_roles: [],
    reasons: {},
  })),
  deleteUser: vi.fn(),
  previewUserDeletion: fixtures.previewDeletion,
  deleteUsers: fixtures.deleteUsers,
  verifyPasswordReset: fixtures.verifyReset,
  generateResetPassword: fixtures.generateReset,
  resetUserPassword: fixtures.completeReset,
}));
vi.mock("@/services/userImportService", () => ({
  previewUserImport: fixtures.previewImport,
  executeUserImport: fixtures.executeImport,
  closeUserImport: vi.fn(async () => undefined),
  downloadUserImportWorkbook: fixtures.downloadImport,
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  createGroup: vi.fn(),
  updateGroup: fixtures.updateGroup,
  deleteGroup: vi.fn(),
  addUserToGroup: fixtures.addUser,
  // GroupMembersPanel adds a user to several groups in one call and receives
  // one result row per group; UserList still uses the single-group function.
  addUserToGroups: fixtures.addUsers,
  removeUserFromGroup: vi.fn(),
  getGroupMembers: vi.fn(async () => [fixtures.users[0]]),
  updateGroupMembers: fixtures.updateMembers,
  moveGroup: vi.fn(),
}));
vi.mock("@/services/resourceGrantService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/resourceGrantService")>()),
  getGroupGrants: fixtures.getGroupGrants,
}));
beforeEach(() => {
  fixtures.provider = "cas";
  fixtures.viewerId = "viewer";
  fixtures.userTotal = 2;
  vi.clearAllMocks();
  fixtures.previewDeletion.mockReset().mockResolvedValue({
    user_count: 1,
    personal_kb_count: 0,
    personal_kb_owner_count: 0,
  });
  fixtures.addUsers.mockImplementation(
    async (userId: string, groupIds: number[]) =>
      groupIds.map((groupId) => ({
        group_id: groupId,
        user_id: userId,
        group_user_id: 1,
        already_member: false,
      }))
  );
});
// The resource components mark shared queries as outdated through the query client.
function renderInClient(ui: ReactElement) {
  return render(
    <QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>
  );
}

function groupView() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <GroupList tenantId="tenant" />
    </QueryClientProvider>
  );
}
describe("resource identity operations", () => {
  it("shows tenant role names in the import preview and completed rows", async () => {
    fixtures.getRoleOptions.mockResolvedValueOnce([
      { role_id: "R1", role_name: "测试", is_builtin: false },
    ]);
    const row = {
      line: 2,
      email: "custom-role@example.test",
      name: "Role tester",
      action: "create",
      groups: "",
    };
    fixtures.previewImport.mockResolvedValueOnce({
      batch_id: "tenant-roles",
      summary: { problem: 0 },
      rows: [{ ...row, roles: "R1" }],
    });
    fixtures.executeImport.mockResolvedValueOnce({
      summary: { create: 1 },
      rows: [{ ...row, roles: "USER, R1, R999" }],
      result_available: true,
    });

    renderInClient(<UserList tenantId="tenant" />);
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.userImport.title" })
    );
    const dialog = within(await screen.findByRole("dialog"));
    fireEvent.change(document.querySelector('input[type="file"]')!, {
      target: { files: [new File(["fixture"], "users.xlsx")] },
    });
    expect(await dialog.findByText("测试")).toBeVisible();
    fireEvent.click(
      dialog.getByRole("button", { name: "tenantResources.userImport.confirm" })
    );
    const result = await dialog.findByText(/user\.role\.user.*测试.*R999/);
    expect(result).toBeVisible();
    expect(result).not.toHaveTextContent("R1");
  });

  it.each([ASSET_OWNER_TENANT_ID, DEFAULT_TENANT_ID])(
    "hides import from the virtual tenant %s even for platform administrators",
    (tenantId) => {
      fixtures.viewerRole = "SU";
      try {
        renderInClient(<UserList tenantId={tenantId} />);
        expect(
          screen.queryByRole("button", {
            name: "tenantResources.userImport.title",
          })
        ).not.toBeInTheDocument();
      } finally {
        fixtures.viewerRole = "ADMIN";
      }
    }
  );

  it.each([
    ["users", "tenantResources.limit.users"],
    ["group_members", "tenantResources.limit.groupMembers"],
  ])("explains the %s limit on import", async (resource, key) => {
    fixtures.previewImport.mockResolvedValueOnce({
      batch_id: "limit",
      summary: { total: 1, create: 1, problem: 0 },
      rows: [
        {
          line: 2,
          email: "limit@example.test",
          name: "Import user",
          action: "create",
          roles: "",
        },
      ],
    });
    fixtures.executeImport.mockRejectedValueOnce(
      new ApiError("120104", "User limit", { resource, limit: 12 })
    );
    const onImported = vi.fn();
    render(
      <UserImportDrawer
        tenantId="tenant"
        roleLabel={(role) => role}
        onClose={vi.fn()}
        onImported={onImported}
      />
    );
    const dialog = within(await screen.findByRole("dialog"));
    fireEvent.change(document.querySelector('input[type="file"]')!, {
      target: { files: [new File(["fixture"], "users.xlsx")] },
    });
    fireEvent.click(
      await dialog.findByRole("button", {
        name: "tenantResources.userImport.confirm",
      })
    );
    expect(await dialog.findByText(`${key}:12`)).toBeVisible();
    expect(onImported).not.toHaveBeenCalled();
  });

  it("shows import warnings, previews default roles, and reveals result passwords individually", async () => {
    const user = {
      line: 2,
      email: "import@example.test",
      name: "Import user",
      roles: "",
      groups: "",
    };
    const second = { ...user, line: 3, email: "second@example.test" };
    const existing = { ...user, line: 4, email: "existing@example.test" };
    const password = "FirstFixturePassword42";
    const secondPassword = "SecondFixturePassword42";
    fixtures.previewImport
      .mockResolvedValueOnce({
        batch_id: "invalid",
        summary: { problem: 1 },
        rows: [
          { ...user, action: "problem", issues: [{ code: "password_weak" }] },
        ],
      })
      .mockResolvedValueOnce({
        batch_id: "valid",
        summary: { problem: 0 },
        rows: [
          { ...user, action: "create" },
          { ...second, action: "create" },
          { ...existing, action: "update" },
        ],
      });
    fixtures.executeImport.mockResolvedValueOnce({
      summary: { create: 2, update: 1 },
      rows: [
        { ...user, action: "create", password },
        { ...second, action: "create", password: secondPassword },
        { ...existing, action: "update" },
      ],
      result_available: true,
    });
    fixtures.downloadImport
      .mockRejectedValueOnce(
        new ApiError("batch_unavailable", "expired preview")
      )
      .mockRejectedValueOnce(
        new ApiError("batch_unavailable", "expired result")
      );
    render(
      <UserImportDrawer
        tenantId="tenant"
        roleLabel={(role) => roleLabelKey(role) ?? role}
        onClose={vi.fn()}
        onImported={vi.fn()}
      />
    );
    const dialog = within(await screen.findByRole("dialog"));
    const upload = () =>
      fireEvent.change(document.querySelector('input[type="file"]')!, {
        target: { files: [new File(["fixture"], "users.xlsx")] },
      });
    upload();
    const warning = await dialog.findByText(
      "tenantResources.userImport.resolveProblems"
    );
    expect(
      warning.compareDocumentPosition(dialog.getByRole("table")) &
        Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
    expect(
      dialog.getByRole("button", { name: "tenantResources.userImport.confirm" })
    ).toBeDisabled();
    fireEvent.click(
      dialog.getByRole("button", {
        name: "tenantResources.userImport.downloadProblems",
      })
    );
    await dialog.findByText(
      "tenantResources.userImport.error.batch_unavailable"
    );

    fireEvent.click(
      dialog.getByRole("button", {
        name: "tenantResources.userImport.uploadAgain",
      })
    );
    await dialog.findByText("tenantResources.userImport.dropFile");
    upload();
    const confirm = await dialog.findByRole("button", {
      name: "tenantResources.userImport.confirm",
    });
    const newRow = within(
      dialog.getByRole("row", { name: /import@example\.test/ })
    );
    const existingRow = within(
      dialog.getByRole("row", { name: /existing@example\.test/ })
    );
    expect(newRow.getByText("user.role.user")).toBeVisible();
    expect(existingRow.queryByText("user.role.user")).not.toBeInTheDocument();
    expect(
      existingRow.getByText("tenantResources.userImport.preserveBlank")
    ).toBeVisible();
    fireEvent.click(confirm);
    const help = await dialog.findByRole("button", {
      name: "tenantResources.userImport.resultHint",
    });
    expect(help.closest("th")).toHaveTextContent(
      "tenantResources.userImport.password"
    );
    expect(
      dialog.queryByText("tenantResources.userImport.resultHint")
    ).toBeNull();
    const passwordRow = within(
      dialog.getByRole("row", { name: /import@example\.test/ })
    );
    expect(dialog.queryByText(password)).not.toBeInTheDocument();
    expect(dialog.queryByText(secondPassword)).not.toBeInTheDocument();
    expect(
      dialog.getAllByRole("button", { name: "common.showPassword" })
    ).toHaveLength(2);
    fireEvent.click(
      passwordRow.getByRole("button", { name: "common.showPassword" })
    );
    expect(passwordRow.getByText(password)).toBeVisible();
    expect(dialog.queryByText(secondPassword)).not.toBeInTheDocument();
    fireEvent.click(
      passwordRow.getByRole("button", { name: "common.hidePassword" })
    );
    expect(dialog.queryByText(password)).not.toBeInTheDocument();
    fireEvent.click(
      dialog.getByRole("button", {
        name: "tenantResources.userImport.download",
      })
    );
    await dialog.findByText(
      "tenantResources.userImport.error.result_unavailable"
    );
    expect(
      dialog.queryByText("tenantResources.userImport.error.batch_unavailable")
    ).toBeNull();
  });

  it("keeps user search and rows visible in read-only mode", () => {
    renderInClient(<UserList tenantId="tenant" readOnly />);

    expect(
      screen.getByPlaceholderText("tenantResources.users.searchUsernameOrEmail")
    ).toBeVisible();
    expect(screen.getByText("本地用户名")).toBeVisible();
    expect(screen.getByText("同名用户")).toBeVisible();
    expect(
      screen.queryByRole("button", { name: "tenantResources.users.editUser" })
    ).toBeNull();
    expect(
      screen.queryByRole("button", { name: "tenantResources.users.deleteUser" })
    ).toBeNull();
  });

  it.each([
    ["cas", "tenantResources.users.searchUsernameOrEmail"],
    ["local", "tenantResources.users.searchPlaceholder"],
  ])(
    "shows username before email and keeps search visible in read-only %s mode",
    (provider, searchKey) => {
      fixtures.provider = provider;
      renderInClient(<UserList tenantId="tenant" readOnly />);

      const headers = screen.getAllByRole("columnheader");
      expect(headers[0]).toHaveTextContent("common.username");
      expect(headers[1]).toHaveTextContent("tenantResources.users.email");
      expect(screen.getByPlaceholderText(searchKey)).toBeVisible();
      expect(screen.getAllByRole("row")).toHaveLength(3);
      expect(screen.getByText("本地用户名")).toBeVisible();
      if (provider === "cas") {
        expect(screen.getByText("同名用户")).toBeVisible();
      } else {
        expect(screen.getByText("a@test")).toBeVisible();
      }
      expect(
        screen.queryByRole("button", {
          name: "tenantResources.userImport.title",
        })
      ).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "common.edit" })).toBeNull();
      expect(
        screen.queryByRole("button", { name: "common.delete" })
      ).toBeNull();
      expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
      expect(
        screen.queryByRole("button", {
          name: "tenantResources.users.resetPassword",
        })
      ).not.toBeInTheDocument();
    }
  );

  it("clears the selected user and hides the bulk actions on pagination", async () => {
    fixtures.userTotal = 22;
    renderInClient(<UserList tenantId="tenant" />);
    const row = screen.getAllByRole("row")[1];
    const checkbox = within(row).getByRole("checkbox");
    fireEvent.click(checkbox);
    expect(checkbox).toBeChecked();
    expect(
      screen.getByText("tenantResources.users.selectedCount")
    ).toBeVisible();

    fireEvent.click(within(screen.getByTitle("2")).getByRole("button"));
    await waitFor(() =>
      expect(fixtures.userList).toHaveBeenLastCalledWith(
        "tenant",
        2,
        10,
        expect.any(Object)
      )
    );
    expect(checkbox).not.toBeChecked();
    expect(
      screen.queryByRole("button", {
        name: "tenantResources.users.batchDelete",
      })
    ).not.toBeInTheDocument();
  });

  it("shows unavailable knowledge details and still lets the administrator confirm deletion", async () => {
    fixtures.previewDeletion.mockResolvedValueOnce({
      user_count: 1,
      personal_kb_count: null,
      personal_kb_owner_count: null,
    });
    fixtures.deleteUsers.mockResolvedValueOnce(1);
    renderInClient(<UserList tenantId="tenant" />);
    fireEvent.click(
      within(screen.getAllByRole("row")[1]).getByRole("checkbox")
    );
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.users.batchDelete" })
    );

    const dialog = within(await screen.findByRole("dialog"));
    await dialog.findByText(
      "tenantResources.users.personalKnowledgeDetailsUnavailable"
    );
    expect(
      dialog.getByText("tenantResources.users.deletionUserCount:1")
    ).toBeInTheDocument();
    const confirm = dialog.getByRole("button", { name: "common.delete" });
    expect(confirm).toBeEnabled();
    expect(fixtures.deleteUsers).not.toHaveBeenCalled();
    fireEvent.click(confirm);
    await waitFor(() =>
      expect(fixtures.deleteUsers).toHaveBeenCalledWith("tenant", ["a"])
    );
  });

  it("shows just the selected user count when no personal knowledge bases will be removed", async () => {
    renderInClient(<UserList tenantId="tenant" />);
    fireEvent.click(
      within(screen.getAllByRole("row")[1]).getByRole("checkbox")
    );
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.users.batchDelete" })
    );

    const dialog = within(await screen.findByRole("dialog"));
    await waitFor(() =>
      expect(
        dialog.getByRole("button", { name: "common.delete" })
      ).toBeEnabled()
    );
    expect(
      dialog.getByText("tenantResources.users.deletionUserCount:1")
    ).toBeInTheDocument();
    expect(
      dialog.queryByText("tenantResources.users.deletionNoPersonalKnowledge")
    ).not.toBeInTheDocument();
    expect(
      dialog.queryByRole("heading", {
        name: "tenantResources.users.deletionKnowledgeBases",
      })
    ).not.toBeInTheDocument();
  });

  it("shows the selected user count and groups personal knowledge bases by user", async () => {
    fixtures.previewDeletion.mockResolvedValueOnce({
      user_count: 2,
      personal_kb_count: 2,
      personal_kb_owner_count: 2,
      personal_knowledge_bases: [
        { owner_id: "a", knowledge_bases: [{ id: "kb-a", name: "Notes" }] },
        {
          owner_id: "b",
          knowledge_bases: [{ id: "kb-b", name: "References" }],
        },
      ],
    });
    renderInClient(<UserList tenantId="tenant" />);
    const [, first, second] = screen.getAllByRole("row");
    fireEvent.click(within(first).getByRole("checkbox"));
    fireEvent.click(within(second).getByRole("checkbox"));
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.users.batchDelete" })
    );

    const dialog = within(await screen.findByRole("dialog"));
    await dialog.findByText("tenantResources.users.deletionImpactHint");
    expect(
      dialog.getByText("tenantResources.users.deletionUserCount:2")
    ).toBeInTheDocument();
    expect(
      dialog.getByText("本地用户名 (a@test)").nextElementSibling
    ).toHaveTextContent("Notes");
    expect(
      dialog.getByText("同名用户 (b@test)").nextElementSibling
    ).toHaveTextContent("References");
    expect(fixtures.previewDeletion).toHaveBeenCalledWith("tenant", ["a", "b"]);
    expect(fixtures.deleteUsers).not.toHaveBeenCalled();
  });

  it("lists a single user's personal knowledge bases without a user count", async () => {
    fixtures.previewDeletion.mockResolvedValueOnce({
      user_count: 1,
      personal_kb_count: 1,
      personal_kb_owner_count: 1,
      personal_knowledge_bases: [
        { owner_id: "a", knowledge_bases: [{ id: "kb-a", name: "Notes" }] },
      ],
    });
    renderInClient(<UserList tenantId="tenant" />);
    fireEvent.click(
      within(screen.getAllByRole("row")[1]).getByRole("button", {
        name: "common.delete",
      })
    );

    const dialog = within(await screen.findByRole("dialog"));
    expect(await dialog.findByText("Notes")).toBeInTheDocument();
    expect(
      dialog.queryByText("tenantResources.users.deletionUserCount:1")
    ).not.toBeInTheDocument();
  });

  it.each(["manual", "generated"])(
    "verifies the administrator before using a %s password and shows the result",
    async (mode) => {
      const replacement = " NewFixturePassword42 ";
      fixtures.verifyReset
        .mockRejectedValueOnce(new ApiError("110104", "invalid credentials"))
        .mockResolvedValueOnce("reset-proof");
      fixtures.generateReset.mockResolvedValueOnce(replacement);
      fixtures.completeReset.mockResolvedValueOnce(replacement);
      renderInClient(<UserList tenantId="tenant" />);
      fireEvent.click(
        within(screen.getAllByRole("row")[1]).getByRole("button", {
          name: "tenantResources.users.resetPassword",
        })
      );
      const adminInput = await screen.findByLabelText(
        "tenantResources.users.resetPasswordLoginPassword"
      );
      expect(
        screen.getByText("tenantResources.users.resetPasswordTitle:a@test")
      ).toBeInTheDocument();
      fireEvent.change(adminInput, { target: { value: "wrong-password" } });
      fireEvent.click(
        within(screen.getByRole("dialog")).getByRole("button", {
          name: "common.confirm",
        })
      );
      await screen.findByText(
        "tenantResources.users.resetPasswordInvalidCredentials"
      );
      expect(
        screen.queryByLabelText("profile.newPassword")
      ).not.toBeInTheDocument();
      expect(fixtures.completeReset).not.toHaveBeenCalled();

      fireEvent.change(adminInput, { target: { value: "correct-password" } });
      fireEvent.click(
        within(screen.getByRole("dialog")).getByRole("button", {
          name: "common.confirm",
        })
      );
      const newInput = await screen.findByLabelText("profile.newPassword");
      expect(newInput).toHaveAttribute("type", "password");
      const copyButton = () =>
        screen.queryByRole("button", {
          name: "tenantResources.users.resetPasswordCopy",
        });
      expect(copyButton()).not.toBeInTheDocument();
      expect(
        screen.getByText("tenantResources.users.resetPasswordTitle:a@test")
      ).toBeInTheDocument();
      if (mode === "manual") {
        fireEvent.change(newInput, { target: { value: replacement } });
      } else {
        fireEvent.click(
          screen.getByRole("button", {
            name: "tenantResources.users.resetPasswordGenerate",
          })
        );
      }
      await waitFor(() => expect(newInput).toHaveValue(replacement));
      expect(newInput).toHaveAttribute("type", "password");
      fireEvent.click(
        screen.getByRole("button", { name: "common.showPassword" })
      );
      expect(newInput).toHaveAttribute("type", "text");
      fireEvent.click(
        within(screen.getByRole("dialog")).getByRole("button", {
          name: "common.confirm",
        })
      );
      await screen.findByText("tenantResources.users.resetPasswordSuccess");
      const finishedInput = screen.getByLabelText("profile.newPassword");
      expect(finishedInput).toHaveValue(replacement);
      expect(finishedInput).toHaveAttribute("type", "password");
      fireEvent.click(
        screen.getByRole("button", { name: "common.showPassword" })
      );
      expect(finishedInput).toHaveAttribute("type", "text");
      fireEvent.click(
        screen.getByRole("button", { name: "common.hidePassword" })
      );
      expect(finishedInput).toHaveAttribute("type", "password");
      expect(fixtures.completeReset).toHaveBeenCalledWith(
        "a",
        "reset-proof",
        replacement
      );

      const writeText = vi.mocked(navigator.clipboard.writeText);
      writeText.mockReset().mockResolvedValue(undefined);
      try {
        if (mode === "generated") {
          writeText.mockRejectedValueOnce(
            new DOMException("Permission denied", "NotAllowedError")
          );
          fireEvent.click(copyButton()!);
          await screen.findByText(
            "tenantResources.users.resetPasswordCopyFailed"
          );
          expect(screen.getByLabelText("profile.newPassword")).toHaveValue(
            replacement
          );
          expect(
            screen.queryByRole("button", { name: "common.copied" })
          ).not.toBeInTheDocument();
          writeText.mockClear();
        }
        fireEvent.click(copyButton()!);
        await screen.findByRole("button", { name: "common.copied" });
        expect(writeText).toHaveBeenCalledExactlyOnceWith(replacement);
        expect(
          screen.queryByText("tenantResources.users.resetPasswordCopyFailed")
        ).not.toBeInTheDocument();
      } finally {
        writeText.mockReset().mockResolvedValue(undefined);
      }
    }
  );

  it("keeps the editor open and does not refresh identity when saving roles fails", async () => {
    fixtures.viewerId = "a";
    const detail = "Cannot remove the last active tenant administrator";
    fixtures.updateUser.mockRejectedValueOnce(new ApiError(409, detail));
    renderInClient(<UserList tenantId="tenant" />);
    fireEvent.click(
      within(screen.getAllByRole("row")[1]).getAllByRole("button")[0]
    );
    await screen.findByDisplayValue("同名用户");
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await screen.findByText("tenantResources.users.lastAdminRoleLocked");
    expect(screen.queryByText(detail)).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("dialog")).toBeVisible());
    expect(fixtures.authRefetch).not.toHaveBeenCalled();
  });

  it.each(["a", "viewer"])(
    "refreshes the current identity only when saving that viewer's own roles (%s)",
    async (viewerId) => {
      fixtures.viewerId = viewerId;
      renderInClient(<UserList tenantId="tenant" />);
      fireEvent.click(
        within(screen.getAllByRole("row")[1]).getAllByRole("button")[0]
      );
      await screen.findByDisplayValue("同名用户");
      fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
      await waitFor(() =>
        expect(fixtures.updateUser).toHaveBeenCalledWith("a", {
          roles: ["USER"],
        })
      );
      await waitFor(() =>
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
      );
      expect(fixtures.authRefetch).toHaveBeenCalledTimes(
        viewerId === "a" ? 1 : 0
      );
    }
  );

  it("shows names in user rows, edit and confirmation but saves original user ID and role", async () => {
    renderInClient(<UserList tenantId="tenant" />);
    expect(
      screen.getByRole("columnheader", { name: "common.username" })
    ).toBeInTheDocument();
    expect(screen.getByText("本地用户名")).toBeVisible();
    expect(screen.getByText("同名用户")).toBeVisible();
    const row = screen.getAllByRole("row")[1];
    fireEvent.click(within(row).getAllByRole("button")[0]);
    expect(await screen.findByDisplayValue("同名用户")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await waitFor(() =>
      expect(fixtures.updateUser).toHaveBeenCalledWith("a", { roles: ["USER"] })
    );
    fireEvent.click(within(row).getByRole("button", { name: "common.delete" }));
    const dialog = await screen.findByRole("dialog");
    await waitFor(() =>
      expect(
        within(dialog).getByRole("button", { name: "common.delete" })
      ).toBeEnabled()
    );
    expect(
      within(dialog).getByText("tenantResources.users.deletionConfirmSingle")
    ).toBeInTheDocument();
    expect(
      within(dialog).queryByText(
        "tenantResources.users.deletionNoPersonalKnowledge"
      )
    ).not.toBeInTheDocument();
    expect(within(dialog).getByText("同名用户")).toBeInTheDocument();
    expect(
      within(dialog).queryByText("tenantResources.users.deletionUserCount:1")
    ).not.toBeInTheDocument();
    expect(
      within(dialog).queryByText("tenantResources.users.deletionKnowledgeBases")
    ).not.toBeInTheDocument();
    fireEvent.click(
      within(dialog).getByRole("button", { name: "common.cancel" })
    );
    const search = screen.getByPlaceholderText(
      "tenantResources.users.searchUsernameOrEmail"
    );
    fireEvent.change(search, { target: { value: "本地用户名" } });
    expect(fixtures.userList).toHaveBeenLastCalledWith("tenant", 1, 10, {
      search: "本地用户名",
      roles: [],
      groupIds: [],
    });
    fireEvent.change(search, { target: { value: "a@test" } });
    expect(fixtures.userList).toHaveBeenLastCalledWith("tenant", 1, 10, {
      search: "a@test",
      roles: [],
      groupIds: [],
    });
  });
  it("shows local usernames before emails, including when a username is missing", () => {
    fixtures.provider = "local";
    renderInClient(<UserList tenantId="tenant" />);
    const headers = screen.getAllByRole("columnheader");
    expect(headers[1]).toHaveTextContent("common.username");
    expect(headers[2]).toHaveTextContent("tenantResources.users.email");
    const [, namedUser, unnamedUser] = screen.getAllByRole("row");
    const namedCells = within(namedUser).getAllByRole("cell");
    const unnamedCells = within(unnamedUser).getAllByRole("cell");
    expect(namedCells[1]).toHaveTextContent(/^本地用户名$/);
    expect(namedCells[2]).toHaveTextContent(/^a@test$/);
    expect(unnamedCells[1]).toHaveTextContent(/^-$/);
    expect(unnamedCells[2]).toHaveTextContent(/^b@test$/);
    expect(screen.queryByText("同名用户")).not.toBeInTheDocument();
    expect(
      screen.getByPlaceholderText("tenantResources.users.searchPlaceholder")
    ).toBeInTheDocument();
  });
  it.each(["cas", "local"])(
    "matches API-key owner and creator headers to the %s viewer",
    (provider) => {
      fixtures.provider = provider;
      render(<ApiKeyList tenantId="tenant" />);
      const suffix = provider === "cas" ? "Username" : "Email";
      for (const role of ["owner", "creator"]) {
        expect(
          screen.getByRole("columnheader", {
            name: `tenantResources.apiKeys.${role}${suffix}`,
          })
        ).toBeInTheDocument();
      }
      expect(
        screen.getByText(provider === "cas" ? "owner" : "a@test")
      ).toBeInTheDocument();
      expect(
        screen.getByText(provider === "cas" ? "creator" : "b@test")
      ).toBeInTheDocument();
    }
  );
  it("renders CAS member options while preserving IDs and email filtering", async () => {
    groupView();
    // The tree selects the first top-level group; the members tab lists its
    // direct members with CAS display names.
    expect((await screen.findAllByText("Team")).length).toBeGreaterThan(0);
    expect(await screen.findByText("同名用户")).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "tenantResources.groups.addMember" })
    );
    const dialog = await screen.findByRole("dialog");
    // The dialog opens with the viewed group as its only target, so that
    // group's own member is already covered and hidden; only the other
    // same-named user is offered.
    expect(within(dialog).queryByText("a@test")).toBeNull();
    expect(within(dialog).getByText("b@test")).toBeInTheDocument();
    // The picker filters by email.
    const search = within(dialog).getByRole("searchbox");
    fireEvent.change(search, { target: { value: "nobody@test" } });
    expect(within(dialog).queryByText("b@test")).toBeNull();
    fireEvent.change(search, { target: { value: "b@test" } });
    expect(within(dialog).getByText("b@test")).toBeInTheDocument();
    // The picker is a table, so a row is chosen with its checkbox rather than
    // by clicking the CAS display name.
    fireEvent.click(
      within(dialog).getByRole("checkbox", { name: "Select row" })
    );
    fireEvent.click(
      within(dialog).getByRole("button", { name: "common.confirm" })
    );
    await waitFor(() =>
      expect(fixtures.addUsers).toHaveBeenCalledWith("b", [7])
    );
    // One request for the user and every target group, not one per group.
    expect(fixtures.addUsers).toHaveBeenCalledTimes(1);
    expect(fixtures.addUser).not.toHaveBeenCalled();
  });
  it("lists direct grants in the selected group's grant tab", async () => {
    groupView();
    const tab = await screen.findByRole("tab", {
      name: "tenantResources.groups.grantTab",
    });
    expect(fixtures.getGroupGrants).not.toHaveBeenCalled();
    fireEvent.click(tab);
    expect(await screen.findByText("Handbook")).toBeInTheDocument();
    expect(fixtures.getGroupGrants).toHaveBeenCalledWith("tenant", 7);
  });
  it("edits name and description from the tree node without touching members", async () => {
    groupView();
    expect((await screen.findAllByText("Team")).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "common.edit" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "common.confirm" })
    );
    await waitFor(() =>
      expect(fixtures.updateGroup).toHaveBeenCalledWith(7, {
        group_name: "Team",
        group_description: "Description",
      })
    );
    expect(fixtures.updateMembers).not.toHaveBeenCalled();
  });
});
