// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, expect, test, vi } from "vitest";
import SkillChatEditor from "@/components/skill/SkillChatEditor";
import { buildEditedSkillFiles } from "@/lib/skillChatDraft";
import {
  applySkillCreationEvent,
  buildSkillSavePayload,
  initialSkillCreationDraft,
} from "@/lib/skillChatDraft";

const api = vi.hoisted(() => ({
  create: vi.fn(),
  update: vi.fn(),
  fetch: vi.fn(),
  list: vi.fn(),
  tags: vi.fn(),
  allowed: true,
  groupsError: false,
  grants: vi.fn(),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { tenantId: "t" },
    hasPermission: () => api.allowed,
    getAccessibleGroupIds: () => [7, 9],
  }),
}));
vi.mock("@/services/groupService", () => ({
  fetchGroupTree: async () => {
    if (api.groupsError) throw new Error("Group lookup failed");
    return [
      { group_id: 7, group_name: "Allowed group" },
      { group_id: 8, group_name: "Other group" },
      { group_id: 9, group_name: "Second group" },
    ];
  },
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
  getResourceGrants: api.grants,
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
vi.mock("@/services/agentConfigService", () => ({
  createSkill: api.create,
  updateSkillById: api.update,
  fetchSkillById: api.fetch,
}));
vi.mock("@/services/skillRepositoryService", () => ({
  fetchMyEditableSkills: api.list,
}));
vi.mock("@/services/tagManagementService", () => ({
  tagManagementApi: { replaceAssignments: api.tags },
}));
vi.mock("@/lib/logger", () => ({ default: { error: vi.fn() } }));
vi.mock("@/components/skill/SkillCreationFiles", () => ({
  default: ({
    files,
    disabled,
    onChange,
  }: {
    files: { path: string; content: string }[];
    disabled: boolean;
    onChange: (files: { path: string; content: string }[]) => void;
  }) => (
    <button
      disabled={disabled}
      onClick={() =>
        onChange(
          files.map((file) =>
            file.path === "SKILL.md"
              ? { ...file, content: "Edited instructions" }
              : file
          )
        )
      }
    >
      Edit file
    </button>
  ),
}));

const drafts = vi.hoisted(() => new Map<string, unknown>());
vi.mock("@/lib/skillLocalDraft", () => ({
  skillLocalDraft: {
    read: async (key: string) => drafts.get(key),
    put: async (key: string, data: unknown) => drafts.set(key, data),
    remove: async (key: string) => drafts.delete(key),
  },
}));
const payload = {
  name: "workspace-summary",
  description: "Summarize workspace",
  source: "custom",
  tags: ["Finance", "Analysis"],
  content: "# Instructions",
  files: [{ path: "references/a.txt", content: "Reference" }],
};
beforeEach(() => {
  drafts.clear();
  api.allowed = true;
  api.groupsError = false;
  api.grants.mockReset().mockResolvedValue({
    scope: "groups",
    items: [
      {
        group_id: 9,
        group_name: "Second group",
        group_path: "Second group",
        action: "edit",
      },
    ],
    can_manage_grants: true,
  });
  api.create
    .mockReset()
    .mockResolvedValue({ success: true, data: { skill_id: 42 } });
  api.update.mockReset().mockResolvedValue({ success: true });
  api.fetch
    .mockReset()
    .mockResolvedValue({ success: true, data: { skill_id: 42 } });
  api.list
    .mockReset()
    .mockResolvedValue({ items: [], pagination: { total_pages: 1 } });
  api.tags.mockReset().mockResolvedValue({});
});
function show(
  overrides: Partial<React.ComponentProps<typeof SkillChatEditor>> = {}
) {
  const props = {
    scopeKey: "t:u:thread-a",
    payload,
    rawFiles: {},
    running: false,
    onDraftChange: vi.fn(),
    onSaved: vi.fn(),
    ...overrides,
  };
  const result = render(
    <QueryClientProvider client={new QueryClient()}>
      <App>
        <SkillChatEditor {...props} />
      </App>
    </QueryClientProvider>
  );
  return { ...result, props };
}
async function advance() {
  const next = screen.getByRole("button", { name: "skillCreation.next" });
  await waitFor(() => expect(next).toBeEnabled());
  await act(async () => {
    fireEvent.click(next);
  });
  await screen.findByRole("button", { name: "common.confirm" });
}
async function chooseGroups() {
  fireEvent.click(
    await screen.findByRole("radio", { name: "resourceGrant.specificGroups" })
  );
}
async function confirm() {
  const next = screen.queryByRole("button", { name: "skillCreation.next" });
  if (next) {
    await waitFor(() => expect(next).toBeEnabled());
    await act(async () => {
      fireEvent.click(next);
    });
    if (!screen.queryByRole("button", { name: "common.confirm" })) return;
  }
  const button = screen.getByRole("button", { name: "common.confirm" });
  await waitFor(() => expect(button).toBeEnabled());
  await act(async () => {
    fireEvent.click(button);
  });
}

test("switches single-select tags directly and allows clearing the choice", async () => {
  show();
  fireEvent.click(
    await screen.findByRole("button", { name: "tagManagement.action.addTags" })
  );
  const finance = await screen.findByRole("radio", { name: "Finance" });
  const analysis = screen.getByRole("radio", { name: "Analysis" });
  await waitFor(() => expect(finance).toBeChecked());
  fireEvent.click(analysis);
  expect(finance).not.toBeChecked();
  expect(analysis).toBeChecked();
  fireEvent.click(
    screen.getByRole("button", {
      name: "tagManagement.groupedFilter.clearGroup",
    })
  );
  expect(analysis).not.toBeChecked();
});

test("serializes edited metadata and supplementary files for the next generation", () => {
  const edited = {
    ...payload,
    name: 'name: with "quotes"',
    description: "First line\nSecond line",
  };
  expect(
    buildSkillSavePayload({
      ...initialSkillCreationDraft,
      complete: true,
      files: buildEditedSkillFiles(edited),
    })
  ).toEqual(edited);
});
test("updating only an attachment keeps edited instructions free of YAML", () => {
  const draft = {
    ...initialSkillCreationDraft,
    complete: true,
    files: buildEditedSkillFiles(payload),
  };
  const path = "references/a.txt";
  const result = [
    { type: "target_files", paths: [path] },
    { type: "agent_new_run" },
    {
      type: "skill_metadata",
      name: payload.name,
      description: "New",
      tags: [],
    },
    { type: "file_content", path, content: "Updated" },
    { type: "done" },
  ].reduce<ReturnType<typeof applySkillCreationEvent>>(
    applySkillCreationEvent,
    draft
  );
  expect(buildSkillSavePayload(result)).toMatchObject({
    description: "New",
    content: payload.content,
    files: [{ path, content: "Updated" }],
  });
});
test("confirms a new skill with actual edited files, no implicit grants and canonical tags", async () => {
  const { props } = show();
  expect(screen.queryByText("skillManagement.form.source")).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "Edit file" }));
  expect(props.onDraftChange).toHaveBeenCalledWith(
    expect.objectContaining({
      content: "Edited instructions",
      files: payload.files,
    })
  );
  await confirm();
  await waitFor(() => expect(props.onSaved).toHaveBeenCalled());
  expect(api.create).toHaveBeenCalledWith(
    expect.objectContaining({
      name: payload.name,
      content: "Edited instructions",
      grant: { scope: "groups", items: [] },
      tags: [],
      files: payload.files,
    })
  );
  expect(api.create.mock.calls[0][0]).not.toHaveProperty("group_ids");
  expect(api.create.mock.calls[0][0]).not.toHaveProperty("ingroup_permission");
  expect(api.tags).toHaveBeenCalledWith("skill", "42", { value_ids: [20] });
});
test("updates an already generated saved skill while preserving its ACL and tag assignments", async () => {
  api.list.mockResolvedValue({
    items: [
      {
        skill_id: 99,
        name: payload.name,
        group_ids: [9],
        ingroup_permission: "PRIVATE",
      },
    ],
    pagination: { total_pages: 1 },
  });
  show();
  await confirm();
  await waitFor(() => expect(api.update).toHaveBeenCalled());
  expect(api.create).not.toHaveBeenCalled();
  expect(api.update.mock.calls[0][0]).toBe(99);
  expect(api.update.mock.calls[0][1]).not.toHaveProperty("group_ids");
  expect(api.update.mock.calls[0][1]).not.toHaveProperty("grant");
  expect(api.grants).toHaveBeenCalledWith("skill", "99");
  expect(api.tags).not.toHaveBeenCalled();
});
test("retries a failed tag write using the newly created ID instead of creating another skill", async () => {
  api.tags.mockRejectedValueOnce(new Error("Tag write failed"));
  const { props } = show();
  await confirm();
  expect(await screen.findByText("Tag write failed")).toBeVisible();
  expect(props.onSaved).not.toHaveBeenCalled();
  await confirm();
  await waitFor(() => expect(props.onSaved).toHaveBeenCalled());
  expect(api.create).toHaveBeenCalledTimes(1);
  expect(api.update).toHaveBeenCalledWith(42, expect.anything());
  expect(api.tags).toHaveBeenCalledTimes(2);
});
test("keeps failed save edits and requires a successful existing-resource lookup before saving", async () => {
  api.list.mockRejectedValueOnce(new Error("Network"));
  show();
  expect(await screen.findByText("skillChat.lookupFailed")).toBeVisible();
  expect(
    screen.getByRole("button", { name: "skillCreation.next" })
  ).toBeDisabled();
  fireEvent.click(
    screen.getByRole("button", { name: "repository.common.retry" })
  );
  api.create.mockResolvedValueOnce({ success: false, message: "Save failed" });
  fireEvent.change(screen.getByLabelText("skillManagement.form.description"), {
    target: { value: "Manual description" },
  });
  await confirm();
  expect(await screen.findByText("Save failed")).toBeVisible();
  expect(screen.getByLabelText("skillManagement.form.description")).toHaveValue(
    "Manual description"
  );
});
test("restores local edits for the same conversation and never restores them into another scope", async () => {
  const first = show();
  await waitFor(() =>
    expect(
      screen.getByLabelText("skillManagement.form.description")
    ).toBeEnabled()
  );
  fireEvent.change(screen.getByLabelText("skillManagement.form.description"), {
    target: { value: "Local edit" },
  });
  first.unmount();
  const second = show();
  fireEvent.click(
    await screen.findByRole("button", { name: "skillDraft.resume" })
  );
  await waitFor(() =>
    expect(
      screen.getByLabelText("skillManagement.form.description")
    ).toHaveValue("Local edit")
  );
  expect(second.props.onDraftChange).toHaveBeenCalledWith(
    expect.objectContaining({ description: "Local edit" })
  );
  second.unmount();
  show({ scopeKey: "t:u:thread-b" });
  expect(screen.getByLabelText("skillManagement.form.description")).toHaveValue(
    payload.description
  );
});
test("does not save incomplete generation, missing required fields or a forbidden creation", async () => {
  const result = show({ running: true });
  expect(
    screen.getByRole("button", { name: "skillCreation.next" })
  ).toBeDisabled();
  result.unmount();
  drafts.clear();
  const next = show();
  fireEvent.change(screen.getByLabelText("skillManagement.form.name"), {
    target: { value: " " },
  });
  await confirm();
  expect(
    await screen.findByText("skillManagement.form.nameRequired")
  ).toBeVisible();
  expect(api.create).not.toHaveBeenCalled();
  next.unmount();
  api.allowed = false;
  show();
  expect(
    screen.getByRole("button", { name: "skillCreation.next" })
  ).toBeDisabled();
});
test("starts unchecked and saves independent grants across tenant groups", async () => {
  show();
  await advance();
  expect(await screen.findByText("resourceGrant.skillHelp")).toBeVisible();
  await chooseGroups();
  const check = await screen.findByRole("checkbox", { name: "Allowed group" });
  expect(check).not.toBeChecked();
  expect(screen.getByRole("button", { name: "common.confirm" })).toBeDisabled();
  const other = screen.getByRole("checkbox", { name: "Other group" });
  expect(other).not.toBeChecked();
  expect(screen.queryByText("skillCreation.groupPermission")).toBeNull();
  fireEvent.click(check);
  expect(screen.getByText("View")).toBeVisible();
  fireEvent.mouseDown(screen.getByRole("combobox"));
  fireEvent.click(await screen.findByText("Edit"));
  fireEvent.click(other);
  fireEvent.click(
    screen.getByRole("button", { name: "skillCreation.previous" })
  );
  await confirm();
  expect(api.create.mock.calls[0][0].grant).toEqual({
    scope: "groups",
    items: [
      { group_id: 7, action: "edit" },
      { group_id: 8, action: "view" },
    ],
  });
});

test("recovers only explicit choices when reopening the same draft", async () => {
  const first = show();
  await advance();
  await chooseGroups();
  fireEvent.click(
    await screen.findByRole("checkbox", { name: "Allowed group" })
  );
  first.unmount();
  show();
  fireEvent.click(
    await screen.findByRole("button", { name: "skillDraft.resume" })
  );
  await advance();
  expect(
    await screen.findByRole("checkbox", { name: "Allowed group" })
  ).toBeChecked();
  expect(
    screen.getByRole("checkbox", { name: "Second group" })
  ).not.toBeChecked();
  await confirm();
  expect(api.create.mock.calls[0][0].grant.items).toEqual([
    { group_id: 7, action: "view" },
  ]);
});

test("uses the saved action when editing and sends an empty grant on explicit removal", async () => {
  api.list.mockResolvedValue({
    items: [{ skill_id: 99, name: payload.name }],
    pagination: { total_pages: 1 },
  });
  show();
  await advance();
  const check = await screen.findByRole("checkbox", { name: "Second group" });
  expect(check).toBeChecked();
  expect(screen.getByText("Edit")).toBeVisible();
  fireEvent.click(check);
  expect(screen.getByRole("button", { name: "common.confirm" })).toBeDisabled();
  expect(api.update).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("radio", { name: "knowledgeBase.create.access.PRIVATE" })
  );
  await confirm();
  expect(api.update).toHaveBeenCalledWith(
    99,
    expect.objectContaining({
      grant: { scope: "groups", items: [] },
    })
  );
});

test("restores draft content without granting access to legacy preselected groups", async () => {
  const first = show();
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "skillCreation.next" })
    ).toBeEnabled()
  );
  first.unmount();
  await waitFor(() => expect(drafts.size).toBe(1));
  const [key, cached] = [...drafts.entries()][0] as [
    string,
    { data: Record<string, unknown> },
  ];
  delete cached.data.grant;
  Object.assign(cached.data, {
    group_ids: [7, 9],
    ingroup_permission: "READ_ONLY",
    aclTouched: false,
    description: "Legacy content",
    dirty: true,
  });
  drafts.set(key, cached);
  show();
  fireEvent.click(
    await screen.findByRole("button", { name: "skillDraft.resume" })
  );
  await confirm();
  expect(api.create.mock.calls[0][0]).toMatchObject({
    description: "Legacy content",
    grant: { scope: "groups", items: [] },
  });
});

test("creates a manually filled skill before any conversation generation", async () => {
  const { props } = show({
    payload: {
      name: "",
      description: "",
      source: "custom",
      tags: [],
      content: "",
      files: [],
    },
  });
  await confirm();
  expect(
    await screen.findByText("skillManagement.form.nameRequired")
  ).toBeVisible();
  expect(api.create).not.toHaveBeenCalled();
  expect(api.list).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("skillManagement.form.name"), {
    target: { value: "manual-skill" },
  });
  fireEvent.change(screen.getByLabelText("skillManagement.form.description"), {
    target: { value: "Manual description" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Edit file" }));
  await confirm();
  await waitFor(() => expect(props.onSaved).toHaveBeenCalled());
  expect(api.create).toHaveBeenCalledWith(
    expect.objectContaining({
      name: "manual-skill",
      description: "Manual description",
      content: "Edited instructions",
      grant: { scope: "groups", items: [] },
    })
  );
  expect(api.update).not.toHaveBeenCalled();
});

test("validates configuration before groups and saves only after final confirmation", async () => {
  show();
  expect(screen.queryByRole("button", { name: "common.confirm" })).toBeNull();
  await advance();
  expect(api.create).not.toHaveBeenCalled();
  expect(api.update).not.toHaveBeenCalled();
  await chooseGroups();
  expect(
    await screen.findByRole("checkbox", { name: "Allowed group" })
  ).not.toBeChecked();
  fireEvent.click(
    screen.getByRole("button", { name: "skillCreation.previous" })
  );
  expect(screen.getByLabelText("skillManagement.form.name")).toHaveValue(
    payload.name
  );
  fireEvent.change(screen.getByLabelText("skillManagement.form.description"), {
    target: { value: "Changed before saving" },
  });
  await advance();
  expect(
    await screen.findByRole("radio", { name: "resourceGrant.specificGroups" })
  ).toBeChecked();
  expect(screen.getByRole("button", { name: "common.confirm" })).toBeDisabled();
  fireEvent.click(
    screen.getByRole("radio", { name: "knowledgeBase.create.access.PRIVATE" })
  );
  await confirm();
  await waitFor(() => expect(api.create).toHaveBeenCalledOnce());
  expect(api.create).toHaveBeenCalledWith(
    expect.objectContaining({
      description: "Changed before saving",
      grant: { scope: "groups", items: [] },
    })
  );
});

test("allows reaching the group error state but blocks final saving until groups load", async () => {
  api.groupsError = true;
  show();
  await advance();
  expect(await screen.findByText("resourceGrant.loadFailed")).toBeVisible();
  expect(screen.getByRole("button", { name: "common.confirm" })).toBeDisabled();
  expect(api.create).not.toHaveBeenCalled();
  api.groupsError = false;
  fireEvent.click(screen.getByRole("button", { name: "resourceGrant.retry" }));
  await confirm();
  expect(api.create).toHaveBeenCalledOnce();
});
