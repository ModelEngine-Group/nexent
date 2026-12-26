// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { GrantDraft } from "@/types/resourceGrant";
import { App } from "antd";
import { beforeEach, expect, test, vi } from "vitest";
import SkillBuildModal from "@/components/skill/SkillBuildModal";
import type { MyEditableSkillItem } from "@/types/skillRepository";

const api = vi.hoisted(() => ({
  save: vi.fn(),
  getResourceGrants: vi.fn(),
  fetchGroupTree: vi.fn(),
  tags: vi.fn(),
  loadTags: vi.fn(async () => ({ assignments: [{ value_id: 20 }] })),
}));
const drafts = vi.hoisted(() => new Map<string, unknown>());
vi.mock("@/lib/skillLocalDraft", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/skillLocalDraft")>()),
  skillLocalDraft: {
    read: async (key: string) => drafts.get(key),
    put: async (key: string, data: unknown) => drafts.set(key, data),
    remove: async (key: string) => drafts.delete(key),
  },
}));
beforeEach(() => {
  drafts.clear();
  api.save.mockReset().mockResolvedValue(true);
  vi.clearAllMocks();
});
const skill = {
  skill_id: 7,
  updated_at: "2026-12-24T12:00:00Z",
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
  useTagLibraries: () => ({
    data: [{ bucket_key: "default_resource", bucket_id: 1 }],
    loading: false,
  }),
  useTagDefinitions: () => ({
    data: [
      {
        definition_id: 10,
        definition_name: "Topic",
        status: "active",
        selection_mode: "single_select",
        values: [
          { value_id: 20, display_value: "Finance", status: "active" },
          { value_id: 21, display_value: "Analysis", status: "active" },
        ],
      },
    ],
    loading: false,
  }),
}));
vi.mock("@/services/tagManagementService", () => ({
  tagManagementApi: {
    getAssignments: api.loadTags,
    replaceAssignments: api.tags,
  },
}));
vi.mock("@/components/tag/ResourceTagChips", () => ({ default: () => null }));
vi.mock("@/components/tag/ResourceTagPicker", () => ({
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
  api.getResourceGrants.mockResolvedValue(saved);
  api.fetchGroupTree.mockResolvedValue([
    { group_id: 1, group_name: "Original group" },
    { group_id: 2, group_name: "Another group" },
  ]);
});

function editSkill() {
  const onCancel = vi.fn();
  const onSuccess = vi.fn();
  const view = render(
    <QueryClientProvider client={new QueryClient()}>
      <App>
        <SkillBuildModal
          isOpen
          repositoryLayout
          editingSkill={skill}
          onCancel={onCancel}
          onSuccess={onSuccess}
        />
      </App>
    </QueryClientProvider>
  );
  return { onCancel, onSuccess, ...view };
}

test("flushes the latest edit on close and waits for the server without confirmation", async () => {
  const { onCancel, onSuccess } = editSkill();
  const editor = await screen.findByDisplayValue("# Skill instructions");
  await waitFor(() => expect(editor).toBeEnabled());
  let accept!: (saved: boolean) => void;
  api.save.mockImplementationOnce(
    () =>
      new Promise<boolean>((resolve) => {
        accept = resolve;
      })
  );
  fireEvent.change(editor, { target: { value: "# Modified" } });
  fireEvent.click(screen.getByRole("button", { name: "common.close" }));
  await waitFor(() => expect(api.save).toHaveBeenCalledOnce());
  expect(api.save.mock.calls[0][0].content).toBe("# Modified");
  expect(screen.queryByText("skillDraft.closeTitle")).toBeNull();
  expect(onCancel).not.toHaveBeenCalled();
  accept(true);
  await waitFor(() => expect(onCancel).toHaveBeenCalledOnce());
  expect(onSuccess).toHaveBeenCalledOnce();
});

test("edits a repository skill in the same two steps as creation", async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App>
        <SkillBuildModal
          isOpen
          repositoryLayout
          editingSkill={skill}
          exportAction={<button>Export ZIP</button>}
          onCancel={vi.fn()}
          onSuccess={vi.fn()}
        />
      </App>
    </QueryClientProvider>
  );

  const description = await screen.findByLabelText(
    "skillManagement.form.description"
  );
  expect(description).toHaveValue(skill.description);
  expect(
    description.compareDocumentPosition(
      screen.getByText("skillManagement.form.tags")
    ) & Node.DOCUMENT_POSITION_FOLLOWING
  ).toBeTruthy();
  expect(
    screen.getByText("Export ZIP").closest(".ant-drawer-header")
  ).toBeTruthy();
  const editor = await screen.findByDisplayValue("# Skill instructions");
  fireEvent.change(editor, { target: { value: "# Edited" } });
  api.save.mockResolvedValueOnce(true);
  fireEvent.keyDown(editor, { key: "s", ctrlKey: true });
  await waitFor(() => expect(api.save).toHaveBeenCalledOnce());
  expect(api.save.mock.calls[0][0].content).toBe("# Edited");
  expect(editor).toBeVisible();
  await waitFor(() =>
    expect(screen.queryByLabelText("skillCreation.modified")).toBeNull()
  );
  api.save.mockClear();
  expect(screen.queryByRole("button", { name: "common.preview" })).toBeNull();
  expect(screen.getByDisplayValue("# Edited")).toBeVisible();
  expect(
    screen
      .getByRole("heading", { name: skill.name })
      .closest(".ant-drawer-header")
  ).not.toBeNull();
  expect(screen.getByText("skillCreation.parameters")).toBeInTheDocument();
  expect(screen.getByLabelText("skillManagement.detail.files")).toBeVisible();
  expect(screen.queryByRole("checkbox", { name: "Original group" })).toBeNull();
  fireEvent.change(description, { target: { value: "Updated description" } });

  expect(screen.queryByText("skillManagement.form.source")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "skillCreation.next" }));
  const anotherGroup = await screen.findByRole("checkbox", {
    name: "Another group",
  });
  expect(description).not.toBeVisible();
  expect(
    screen.getByRole("checkbox", { name: "Original group" })
  ).toBeChecked();
  fireEvent.click(anotherGroup);
  fireEvent.click(
    screen.getByRole("button", { name: "skillCreation.previous" })
  );
  expect(description).toBeVisible();
  expect(description).toHaveValue("Updated description");

  fireEvent.click(screen.getByRole("button", { name: "skillCreation.next" }));
  fireEvent.click(
    await screen.findByRole("button", {
      name: "common.done",
    })
  );
  await waitFor(() =>
    expect(api.save.mock.calls.at(-1)?.[0].grant?.items).toHaveLength(2)
  );
  const [values, , , , , options] = api.save.mock.calls.at(-1)!;
  expect(values).toMatchObject({
    source: skill.source,
    name: skill.name,
    description: "Updated description",
    content: "# Edited",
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

test("loads assigned tags in the creation picker and submits changes only with the skill", async () => {
  const onCancel = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App>
        <SkillBuildModal
          isOpen
          repositoryLayout
          editingSkill={skill}
          onCancel={onCancel}
          onSuccess={vi.fn()}
        />
      </App>
    </QueryClientProvider>
  );
  expect(await screen.findByText("Finance")).toBeVisible();
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "tagManagement.action.addTags" })
    ).toBeEnabled()
  );
  expect(screen.queryByText("tagManagement.action.editTags")).toBeNull();
  fireEvent.click(
    screen.getByRole("button", { name: "tagManagement.action.addTags" })
  );
  const analysis = await screen.findByRole("radio", { name: "Analysis" });
  expect(screen.getByRole("radio", { name: "Finance" })).toBeChecked();
  fireEvent.click(analysis);
  expect(analysis).toBeChecked();
  expect(api.tags).not.toHaveBeenCalled();
  api.save.mockImplementationOnce(async (...args) => {
    await args[5].onSaved(skill.skill_id);
    return true;
  });
  fireEvent.keyDown(screen.getByDisplayValue("# Skill instructions"), {
    key: "s",
    ctrlKey: true,
  });
  await waitFor(() =>
    expect(api.tags).toHaveBeenCalledWith("skill", "7", { value_ids: [21] })
  );
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "tagManagement.action.addTags" })
    ).toBeEnabled()
  );
  fireEvent.click(screen.getByRole("button", { name: "common.close" }));
  await waitFor(() => expect(onCancel).toHaveBeenCalledOnce());
});

test("autosaves to the server after inactivity, then closes without a second write", async () => {
  const { onCancel } = editSkill();
  const input = await screen.findByDisplayValue("# Skill instructions");
  await waitFor(() => expect(input).toBeEnabled());
  expect(api.save).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { value: "# First" } });
  fireEvent.change(input, { target: { value: "# Last" } });
  expect(api.save).not.toHaveBeenCalled();
  await screen.findByText("skillDraft.serverSaved", {}, { timeout: 6000 });
  expect(api.save).toHaveBeenCalledOnce();
  expect(api.save.mock.calls[0][0].content).toBe("# Last");
  expect(api.save.mock.calls[0][5]).toMatchObject({
    silent: true,
    mode: "edit",
    skillId: 7,
  });
  expect(screen.queryByLabelText("skillCreation.modified")).toBeNull();
  expect(drafts.size).toBe(0);
  fireEvent.click(screen.getByRole("button", { name: "common.close" }));
  expect(onCancel).toHaveBeenCalledOnce();
  expect(api.save).toHaveBeenCalledOnce();
  expect(screen.queryByText("skillDraft.closeTitle")).toBeNull();
});

test("preserves failed edits locally and clears the backup on successful retry", async () => {
  const { onCancel } = editSkill();
  const input = await screen.findByDisplayValue("# Skill instructions");
  await waitFor(() => expect(input).toBeEnabled());
  api.save.mockRejectedValueOnce(new Error("offline"));
  fireEvent.change(input, { target: { value: "# Offline" } });
  await screen.findByText("skillDraft.serverFailed", {}, { timeout: 6000 });
  expect(drafts.size).toBe(1);
  expect(screen.getByLabelText("skillCreation.modified")).toBeVisible();
  expect(onCancel).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("button", { name: "repository.common.retry" })
  );
  await screen.findByText("skillDraft.serverSaved", {}, { timeout: 6000 });
  expect(drafts.size).toBe(0);
  expect(api.save).toHaveBeenCalledTimes(2);
});

test("serializes edits made while a previous save is in flight and closes after the last one", async () => {
  const { onCancel } = editSkill();
  const input = await screen.findByDisplayValue("# Skill instructions");
  await waitFor(() => expect(input).toBeEnabled());
  let finish!: (value: boolean) => void;
  api.save.mockImplementationOnce(
    () =>
      new Promise<boolean>((resolve) => {
        finish = resolve;
      })
  );
  fireEvent.change(input, { target: { value: "# First" } });
  fireEvent.keyDown(input, { key: "s", ctrlKey: true });
  await waitFor(() => expect(api.save).toHaveBeenCalledOnce());
  expect(input).toBeEnabled();
  fireEvent.change(input, { target: { value: "# Last" } });
  fireEvent.click(screen.getByRole("button", { name: "common.close" }));
  expect(api.save).toHaveBeenCalledOnce();
  finish(true);
  await waitFor(() => expect(onCancel).toHaveBeenCalledOnce(), {
    timeout: 5000,
  });
  expect(api.save.mock.calls.map((call) => call[0].content)).toEqual([
    "# First",
    "# Last",
  ]);
  expect(screen.queryByText("skillDraft.closeTitle")).toBeNull();
});

test("creates folders and nested files through the same naming dialog as creation", async () => {
  editSkill();
  const add = await screen.findByRole("button", {
    name: "skillCreation.newFile",
  });
  await waitFor(() => expect(add).toBeEnabled());
  const createEntry = (name: string, prefix?: string) => {
    fireEvent.click(add);
    const input = screen.getByRole("textbox", {
      name: "skillCreation.filePath",
    });
    if (prefix) expect(screen.getByTitle(prefix)).toHaveTextContent(prefix);
    fireEvent.change(input, { target: { value: name } });
    fireEvent.keyDown(input, { key: "Enter" });
  };
  createEntry("scripts");
  expect(screen.getByDisplayValue("# Skill instructions")).toBeVisible();
  expect(api.save).not.toHaveBeenCalled();
  createEntry("tools", "scripts/");
  fireEvent.click(screen.getByText("scripts"));
  createEntry("helper.md", "scripts/");
  expect(screen.queryByRole("button", { name: "common.preview" })).toBeNull();
  const file = screen.getByRole("textbox", {
    name: "skillCreation.fileContent",
  });
  fireEvent.change(file, { target: { value: "# Helper" } });
  fireEvent.keyDown(file, { key: "s", ctrlKey: true });
  await waitFor(() =>
    expect(api.save.mock.calls.at(-1)?.[0].files).toEqual([
      { path: "scripts/helper.md", content: "# Helper" },
    ])
  );
  expect(screen.getByTitle("scripts/helper.md")).toBeVisible();
  expect(screen.getByTitle("Rename")).toBeInTheDocument();
  expect(screen.getByTitle("Delete")).toBeInTheDocument();
});

const draftKey = JSON.stringify(["tenant", "owner", "edit", 7]);
const oldVersion = "2026-12-23T10:00:00Z";

async function restoreConflictingDraft() {
  drafts.set(draftKey, {
    draftId: "local",
    name: skill.name,
    savedAt: oldVersion,
    data: {
      fields: { ...skill, tag_value_ids: [20] },
      files: [{ path: "SKILL.md", content: "# Local draft" }],
      path: "SKILL.md",
      deleted: [],
      version: oldVersion,
    },
  });
  const view = editSkill();
  fireEvent.click(
    await screen.findByText("skillDraft.resume", {}, { timeout: 6000 })
  );
  await screen.findByText("skillDraft.conflict");
  return view;
}

test("closing a stale draft preserves the original version without writing to the server", async () => {
  const { onCancel } = await restoreConflictingDraft();
  fireEvent.click(screen.getByRole("button", { name: "common.close" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "skillDraft.keep" })
  );
  await waitFor(() => expect(onCancel).toHaveBeenCalledOnce());
  expect(api.save).not.toHaveBeenCalled();
  expect(drafts.get(draftKey)).toMatchObject({ data: { version: oldVersion } });
});

test("editing a stale draft stays local until overwrite is explicitly confirmed", async () => {
  await restoreConflictingDraft();
  const editor = screen.getByDisplayValue("# Local draft");
  fireEvent.change(editor, { target: { value: "# Revised" } });
  await waitFor(
    () =>
      expect(drafts.get(draftKey)).toMatchObject({
        data: { version: oldVersion, files: [{ content: "# Revised" }] },
      }),
    { timeout: 5000 }
  );
  expect(api.save).not.toHaveBeenCalled();
  fireEvent.keyDown(editor, { ctrlKey: true, key: "s" });
  const prompt = await screen.findByText("skillDraft.versionChanged", {
    selector: ".ant-modal-confirm-content",
  });
  fireEvent.click(
    within(prompt.closest<HTMLElement>(".ant-modal")!).getByRole("button", {
      name: "common.cancel",
    })
  );
  await waitFor(() => expect(prompt).not.toBeInTheDocument());
  expect(api.save).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "skillDraft.overwrite" }));
  const confirm = await screen.findByText("skillDraft.versionChanged", {
    selector: ".ant-modal-confirm-content",
  });
  fireEvent.click(
    within(confirm.closest<HTMLElement>(".ant-modal")!).getByRole("button", {
      name: "skillDraft.overwrite",
    })
  );
  await waitFor(() => expect(api.save).toHaveBeenCalledOnce());
  expect(api.save.mock.calls[0][0].content).toBe("# Revised");
  await waitFor(() => expect(drafts.size).toBe(0));
});

test("the editor can mount without crypto.randomUUID on HTTP", async () => {
  vi.stubGlobal("crypto", {});
  try {
    editSkill();
    expect(
      await screen.findByDisplayValue("# Skill instructions")
    ).toBeVisible();
  } finally {
    vi.unstubAllGlobals();
  }
});

test.each([false, undefined])(
  "content editors cannot reassign groups with can_manage_grants=%s",
  async (canManage) => {
    api.getResourceGrants.mockResolvedValue({
      ...saved,
      can_manage_grants: canManage,
    });
    editSkill();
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
    fireEvent.click(screen.getByRole("button", { name: "common.done" }));
    await waitFor(() => expect(api.save).toHaveBeenCalledOnce());
    expect(api.save.mock.calls[0][0].grant).toBeUndefined();
    expect(api.save.mock.calls[0][0].description).toBe("Content only");
  }
);

test("retries a failed read before allowing grants to be cleared", async () => {
  api.getResourceGrants.mockRejectedValueOnce(new Error("unavailable"));
  editSkill();
  await screen.findByDisplayValue("# Skill instructions");
  const next = screen.getByRole("button", { name: "skillCreation.next" });
  await waitFor(() => expect(next).toBeEnabled());
  fireEvent.click(next);
  expect(
    await screen.findByText("resourceGrant.loadFailed")
  ).toBeInTheDocument();
  expect(api.fetchGroupTree).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "resourceGrant.retry" }));
  const group = await screen.findByRole("checkbox", { name: "Original group" });
  vi.useFakeTimers();
  try {
    fireEvent.click(group);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(screen.getByText("skillDraft.unsaved")).toBeVisible();
  } finally {
    vi.useRealTimers();
  }
  expect(screen.getByText("resourceGrant.selectGroupsHint")).toBeVisible();
  expect(screen.getByRole("button", { name: "common.done" })).toBeDisabled();
  expect(api.save).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("radio", { name: "knowledgeBase.create.access.PRIVATE" })
  );
  fireEvent.click(screen.getByRole("button", { name: "common.done" }));
  await waitFor(() => expect(api.save).toHaveBeenCalledOnce());
  expect(api.save.mock.calls[0][0].grant).toEqual({
    scope: "groups",
    items: [],
  });
});
