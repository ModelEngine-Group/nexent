// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { beforeEach, expect, test, vi } from "vitest";
import SkillBuildModal from "@/components/skill/SkillBuildModal";
import type { GrantDraft } from "@/types/resourceGrant";
import type { MyEditableSkillItem } from "@/types/skillRepository";

const api = vi.hoisted(() => ({
  save: vi.fn(),
  getResourceGrants: vi.fn(),
  fetchGroupTree: vi.fn(),
}));
const skill = {
  skill_id: 7,
  name: "sample-skill",
  description: "Original description",
  source: "custom",
  tags: [],
  created_by: "owner",
  group_ids: [1, 3],
  ingroup_permission: "READ_ONLY",
  repository_info: [],
} satisfies MyEditableSkillItem;

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { id: "owner", tenantId: "tenant" },
    getAccessibleGroupIds: () => [1, 2],
  }),
}));
vi.mock("@/hooks/permission/usePermission", () => ({
  usePermission: () => ({ isReady: true, can: () => true }),
}));
vi.mock("@/services/groupService", () => ({
  fetchGroupTree: api.fetchGroupTree,
}));
vi.mock("@/services/resourceGrantService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/resourceGrantService")>()),
  getGrantConfig: async () => ({
    scopes: [{ code: "groups" }, { code: "all" }],
    actions: [
      { code: "view", name_en: "View" },
      { code: "edit", name_en: "Edit" },
    ],
    default_scope: "groups",
    default_action: "view",
  }),
  getResourceGrants: api.getResourceGrants,
}));
vi.mock("@/hooks/useTagManagement", () => ({
  useTagLibraries: () => ({}),
  useTagDefinitions: () => ({ refresh: vi.fn() }),
}));
vi.mock("@/components/tag/ResourceTagChips", () => ({ default: () => null }));
vi.mock("@/components/tag/ResourceTagAssignmentModal", () => ({
  default: () => null,
}));
vi.mock("@/components/tag/TagDefinitionManagementModal", () => ({
  default: () => null,
}));
vi.mock("@/app/newchat/assistant-ui/nl2skill-chat-panel", () => ({
  Nl2SkillChatPanel: () => <div>Skill chat</div>,
}));
vi.mock("@/components/skill/SkillCodePreview", () => ({
  SkillCodePreview: () => null,
}));
vi.mock("@/components/common/markdownRenderer", () => ({
  MarkdownRenderer: () => null,
}));
vi.mock("@/services/skillService", () => ({
  fetchSkillsList: async () => [],
  submitSkillForm: api.save,
  findSkillByName: () => undefined,
}));
vi.mock("@/services/agentConfigService", () => ({
  fetchSkillById: async () => ({ success: true, data: skill }),
  fetchSkillFiles: async () => [{ name: "SKILL.md", type: "file" }],
  fetchSkillFileContent: async () => ({ content: "# Skill instructions" }),
}));

const saved: GrantDraft = {
  scope: "groups",
  can_manage_grants: true,
  items: [
    {
      group_id: 1,
      group_name: "Original group",
      group_path: "Original group",
      action: "edit",
    },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  api.getResourceGrants.mockResolvedValue(saved);
  api.fetchGroupTree.mockResolvedValue([
    { group_id: 1, group_name: "Original group" },
    { group_id: 2, group_name: "Another group" },
  ]);
});

function openEditor() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App>
        <SkillBuildModal
          isOpen
          repositoryLayout
          editingSkill={skill}
          onCancel={vi.fn()}
          onSuccess={vi.fn()}
        />
      </App>
    </QueryClientProvider>
  );
}

test("edits a repository skill and individual grants in the same two steps", async () => {
  openEditor();
  const description = await screen.findByLabelText(
    "skillManagement.form.description"
  );
  expect(description).toHaveValue(skill.description);
  expect(
    screen
      .getByRole("heading", { name: skill.name })
      .closest(".ant-drawer-header")
  ).not.toBeNull();
  expect(screen.getByText("skillCreation.parameters")).toBeInTheDocument();
  expect(screen.getByLabelText("resourceCenter.search")).toBeVisible();
  expect(api.getResourceGrants).not.toHaveBeenCalled();
  fireEvent.change(description, { target: { value: "Updated description" } });

  fireEvent.click(screen.getByRole("button", { name: "skillCreation.next" }));
  const nextGroup = await screen.findByRole("checkbox", {
    name: "Another group",
  });
  expect(api.getResourceGrants).toHaveBeenCalledWith("skill", "7");
  expect(description).not.toBeVisible();
  expect(
    screen.getByRole("checkbox", { name: "Original group" })
  ).toBeChecked();
  fireEvent.click(nextGroup);
  expect(nextGroup.closest("tr")).toHaveTextContent("View");
  expect(api.save).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("button", { name: "skillCreation.previous" })
  );
  expect(description).toBeVisible();
  expect(description).toHaveValue("Updated description");

  fireEvent.click(screen.getByRole("button", { name: "skillCreation.next" }));
  expect(
    await screen.findByRole("checkbox", { name: "Another group" })
  ).toBeChecked();
  expect(
    screen.getByRole("checkbox", { name: "Original group" }).closest("tr")
  ).toHaveTextContent("Edit");
  fireEvent.click(
    await screen.findByRole("button", {
      name: "skillManagement.mode.saveChanges",
    })
  );
  await waitFor(() => expect(api.save).toHaveBeenCalledOnce());
  const [values, , , , , options] = api.save.mock.calls[0];
  expect(values).toMatchObject({
    name: skill.name,
    description: "Updated description",
    content: "# Skill instructions",
    grant: {
      scope: "groups",
      items: [
        { group_id: 1, action: "edit" },
        { group_id: 2, action: "view" },
      ],
    },
  });
  expect(options).toMatchObject({ mode: "edit", skillId: skill.skill_id });
});

test.each([false, undefined])(
  "content editors cannot reassign groups with can_manage_grants=%s",
  async (canManage) => {
    api.getResourceGrants.mockResolvedValue({
      ...saved,
      can_manage_grants: canManage,
    });
    openEditor();
    fireEvent.change(
      await screen.findByLabelText("skillManagement.form.description"),
      {
        target: { value: "Content only" },
      }
    );
    fireEvent.click(screen.getByRole("button", { name: "skillCreation.next" }));
    expect(
      (await screen.findByText("Original group")).closest("tr")
    ).toHaveTextContent("Edit");
    expect(screen.queryByText("Another group")).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(api.fetchGroupTree).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByRole("button", { name: "skillManagement.mode.saveChanges" })
    );
    await waitFor(() => expect(api.save).toHaveBeenCalledOnce());
    expect(api.save.mock.calls[0][0].grant).toBeUndefined();
    expect(api.save.mock.calls[0][0].description).toBe("Content only");
  }
);

test("retries a failed read before allowing grants to be cleared", async () => {
  api.getResourceGrants.mockRejectedValueOnce(new Error("unavailable"));
  openEditor();
  await screen.findByLabelText("skillManagement.form.description");
  fireEvent.click(screen.getByRole("button", { name: "skillCreation.next" }));
  expect(
    await screen.findByText("resourceGrant.loadFailed")
  ).toBeInTheDocument();
  expect(api.fetchGroupTree).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "resourceGrant.retry" }));
  fireEvent.click(
    await screen.findByRole("checkbox", { name: "Original group" })
  );
  expect(screen.getByText("resourceGrant.selectGroupsHint")).toBeVisible();
  expect(
    screen.getByRole("button", { name: "skillManagement.mode.saveChanges" })
  ).toBeDisabled();
  expect(api.save).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("radio", { name: "knowledgeBase.create.access.PRIVATE" })
  );
  fireEvent.click(
    screen.getByRole("button", { name: "skillManagement.mode.saveChanges" })
  );
  await waitFor(() => expect(api.save).toHaveBeenCalledOnce());
  expect(api.save.mock.calls[0][0].grant).toEqual({
    scope: "groups",
    items: [],
  });
});
