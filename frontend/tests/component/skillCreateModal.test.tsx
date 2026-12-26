// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { File as NativeFile } from "node:buffer";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import JSZip from "jszip";
import { beforeEach, expect, test, vi } from "vitest";
import SkillCreateModal from "@/components/skill/SkillCreateModal";

const api = vi.hoisted(() => ({
  create: vi.fn(),
  upload: vi.fn(),
  update: vi.fn(),
  tags: vi.fn(),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { tenantId: "tenant" },
    getAccessibleGroupIds: () => [7],
  }),
}));
vi.mock("@/services/groupService", () => ({
  fetchGroupTree: async () => {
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
  getResourceGrants: vi.fn(),
}));
vi.mock("@/hooks/useTagManagement", () => ({
  useTagLibraries: () => ({
    data: [{ bucket_key: "default_resource", bucket_id: 1 }],
  }),
  useTagDefinitions: () => ({
    loading: false,
    data: [
      {
        definition_id: 10,
        definition_name: "Topic",
        selection_mode: "multi_select",
        status: "active",
        values: [{ value_id: 20, display_value: "Finance", status: "active" }],
      },
    ],
  }),
}));
vi.mock("@/services/agentConfigService", () => ({
  createSkill: api.create,
  createSkillFromFile: api.upload,
  updateSkillById: api.update,
}));
vi.mock("@/services/tagManagementService", () => ({
  tagManagementApi: { replaceAssignments: api.tags },
}));
vi.mock("@/const/errorMessageI18n", () => ({
  getTenantResourceLimitMessage: () => null,
}));
vi.mock("@/lib/logger", () => ({ default: { error: vi.fn() } }));
vi.mock("@/components/skill/SkillCreationFiles", () => ({
  default: () => <div>Draft files</div>,
}));

beforeEach(() => {
  api.create
    .mockReset()
    .mockResolvedValue({ success: true, data: { skill_id: 42 } });
  api.upload
    .mockReset()
    .mockResolvedValue({ success: true, data: { skill_id: 43 } });
  api.update.mockReset().mockResolvedValue({ success: true });
  api.tags.mockReset().mockResolvedValue({});
});
function show(
  overrides: Partial<React.ComponentProps<typeof SkillCreateModal>> = {}
) {
  const onClose = vi.fn();
  const onSuccess = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App>
        <SkillCreateModal
          open
          onClose={onClose}
          onSuccess={onSuccess}
          {...overrides}
        />
      </App>
    </QueryClientProvider>
  );
  expect(document.querySelector(".ant-drawer-right")).not.toBeNull();
  expect(document.querySelector(".ant-modal")).toBeNull();
  return { onClose, onSuccess };
}
test("confirms before discarding manual changes", async () => {
  const { onClose } = show();
  fill();
  fireEvent.click(screen.getByRole("button", { name: "common.close" }));
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(
    await screen.findByRole("button", { name: "skillDraft.discard" })
  );
  await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
});

function fill() {
  fireEvent.change(screen.getByLabelText("skillManagement.form.name"), {
    target: { value: "manual-skill" },
  });
  fireEvent.change(screen.getByLabelText("skillManagement.form.description"), {
    target: { value: "Description" },
  });
}

async function chooseGroups() {
  fireEvent.click(
    await screen.findByRole("radio", { name: "resourceGrant.specificGroups" })
  );
}

test("preserves a dirty draft when creation-mode switching is cancelled", async () => {
  show();
  fill();
  fireEvent.click(
    screen.getByRole("button", {
      name: /skillCreation.import skillCreation.importHint/,
    })
  );
  await waitFor(
    () => expect(screen.getByText("skillCreation.discardDraft")).toBeVisible(),
    { timeout: 5000 }
  );
  const cancelButtons = screen.getAllByRole("button", {
    name: "common.cancel",
  });
  fireEvent.click(cancelButtons[cancelButtons.length - 1]);
  expect(screen.getByLabelText("skillManagement.form.name")).toHaveValue(
    "manual-skill"
  );
  expect(api.create).not.toHaveBeenCalled();
});

test("validates configuration before progressing and creates only after group confirmation", async () => {
  const { onSuccess } = show();
  expect(screen.queryByText("skillManagement.form.source")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "skillCreation.next" }));
  expect(
    await screen.findByText("skillManagement.form.nameRequired")
  ).toBeVisible();
  expect(api.create).not.toHaveBeenCalled();
  fill();
  fireEvent.click(screen.getByRole("button", { name: "skillCreation.next" }));
  await waitFor(
    () =>
      expect(
        screen.getByRole("button", { name: "common.confirm" })
      ).toBeEnabled(),
    { timeout: 5000 }
  );
  const privateOption = () =>
    screen.getByRole("radio", { name: "knowledgeBase.create.access.PRIVATE" });
  expect(privateOption()).toBeChecked();
  await chooseGroups();
  expect(screen.getByRole("button", { name: "common.confirm" })).toBeDisabled();
  expect(
    await screen.findByRole("checkbox", { name: "Allowed group" })
  ).not.toBeChecked();
  expect(
    screen.getByRole("checkbox", { name: "Other group" })
  ).not.toBeChecked();
  expect(api.create).not.toHaveBeenCalled();
  fireEvent.click(privateOption());
  fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
  await waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1));
  expect(api.create).toHaveBeenCalledWith(
    expect.objectContaining({
      name: "manual-skill",
      grant: { scope: "groups", items: [] },
      tags: [],
    })
  );
});

test("grants a manual skill to another group in the same tenant", async () => {
  const { onSuccess } = show();
  fill();
  fireEvent.click(screen.getByRole("button", { name: "skillCreation.next" }));
  await chooseGroups();
  fireEvent.click(await screen.findByRole("checkbox", { name: "Other group" }));
  fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
  await waitFor(() => expect(onSuccess).toHaveBeenCalledOnce());
  expect(api.create.mock.calls[0][0].grant).toEqual({
    scope: "groups",
    items: [{ group_id: 8, action: "view" }],
  });
});

test("retries tag configuration against the created skill instead of creating a duplicate", async () => {
  api.tags.mockRejectedValueOnce(new Error("Tag write failed"));
  const { onSuccess } = show();
  fill();
  fireEvent.click(
    screen.getByRole("button", { name: "tagManagement.action.addTags" })
  );
  const tag = await screen.findByRole("checkbox", { name: "Finance" });
  fireEvent.click(tag);
  expect(tag).toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "skillCreation.next" }));
  await waitFor(
    () =>
      expect(
        screen.getByRole("button", { name: "common.confirm" })
      ).toBeEnabled(),
    { timeout: 5000 }
  );
  fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
  expect(await screen.findByText("Tag write failed")).toBeVisible();
  expect(onSuccess).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
  await waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1));
  expect(api.create).toHaveBeenCalledTimes(1);
  expect(api.tags).toHaveBeenLastCalledWith("skill", "42", { value_ids: [20] });
});

test.each([false, true])(
  "parses imports locally and submits the original ZIP only at final confirmation, importOnly=%s",
  async (importOnly) => {
    const { onSuccess } = show({
      importOnly,
      initialMode: importOnly ? "import" : "manual",
    });
    const zip = new JSZip();
    zip.file(
      "SKILL.md",
      "---\nname: imported\ndescription: Imported skill\n---\nBody"
    );
    zip.file("asset.png", new Uint8Array([255]));
    const file = new NativeFile(
      [await zip.generateAsync({ type: "uint8array" })],
      "skill.zip"
    ) as unknown as File;
    if (importOnly) {
      expect(
        screen.queryByRole("button", {
          name: /skillCreation.manual skillCreation.manualHint/,
        })
      ).toBeNull();
    } else {
      fireEvent.click(
        screen.getByRole("button", {
          name: /skillCreation.import skillCreation.importHint/,
        })
      );
    }
    fireEvent.change(screen.getByLabelText("skillCreation.uploadFile"), {
      target: { files: [file] },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "skillCreation.parseFile" })
    );
    await waitFor(() =>
      expect(screen.getByLabelText("skillManagement.form.name")).toHaveValue(
        "imported"
      )
    );
    expect(api.upload).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "skillCreation.next" }));
    if (importOnly) {
      await chooseGroups();
      const group = await screen.findByRole("checkbox", {
        name: "Other group",
      });
      expect(group).not.toBeChecked();
      fireEvent.click(group);
    } else {
      expect(
        await screen.findByRole("radio", {
          name: "knowledgeBase.create.access.PRIVATE",
        })
      ).toBeChecked();
    }
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "common.confirm" })
      ).toBeEnabled()
    );
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await waitFor(() => expect(onSuccess).toHaveBeenCalled());
    expect(api.upload).toHaveBeenCalledWith("imported", file, false, {
      scope: "groups",
      items: importOnly ? [{ group_id: 8, action: "view" }] : [],
    });
    expect(api.update.mock.calls[0][1]).not.toHaveProperty("grant");
    expect(api.update).toHaveBeenCalledWith(
      43,
      expect.objectContaining({ content: "Body" })
    );
  }
);

test("blocks resubmission when creation succeeds without a usable ID", async () => {
  api.create.mockResolvedValueOnce({ success: true, data: {} });
  show();
  fill();
  fireEvent.click(screen.getByRole("button", { name: "skillCreation.next" }));
  await waitFor(
    () =>
      expect(
        screen.getByRole("button", { name: "common.confirm" })
      ).toBeEnabled(),
    { timeout: 5000 }
  );
  fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
  expect(
    await screen.findByText("skillCreation.missingCreatedId")
  ).toBeVisible();
  expect(screen.getByRole("button", { name: "common.confirm" })).toBeDisabled();
  expect(api.create).toHaveBeenCalledTimes(1);
});
