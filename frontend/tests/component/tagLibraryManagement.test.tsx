// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { render } from "./resourceDrawerTestUtils";
import TagManagementProvider from "@/components/tag/TagManagementProvider";
import GroupedTagFilter from "@/components/tag/GroupedTagFilter";
import { useTagDefinitions } from "@/hooks/useTagManagement";
import TagList from "../../app/[locale]/resource-manage/components/resources/TagList";
import TagDefinitionManagementModal from "@/components/tag/TagDefinitionManagementModal";
import { ApiError } from "@/services/api";
import { tagManagementApi } from "@/services/tagManagementService";
import type { TagDefinition, TagLibrary } from "@/types/tagManagement";

const auth = vi.hoisted(() => ({
  user: { tenantId: "tenant-a", role: "ADMIN" },
  hasPermission: () => ["ADMIN", "SU", "ASSET_OWNER"].includes(auth.user.role),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => auth,
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/services/tagManagementService", () => ({
  tagManagementApi: {
    listLibraries: vi.fn(),
    listDefinitions: vi.fn(),
    createDefinition: vi.fn(),
    createValue: vi.fn(),
    updateDefinitionStatus: vi.fn(),
    moveDefinitionToTop: vi.fn(),
    getDefinitionUsage: vi.fn(),
    deleteDefinition: vi.fn(),
    deleteValue: vi.fn(),
    updateValue: vi.fn(),
  },
}));

const libraries = [
  { bucket_id: 1, bucket_key: "default_resource", bucket_name: "Resources" },
  { bucket_id: 2, bucket_key: "knowledge_content", bucket_name: "Content" },
] as TagLibrary[];
const definition: TagDefinition = {
  definition_id: 10,
  bucket_id: 1,
  definition_key: "department",
  definition_name: "Department",
  selection_mode: "multi_select",
  sort_order: 1,
  status: "active",
  active_value_count: 1,
  value_capacity: 1000,
  values: [
    {
      value_id: 20,
      display_value: "Finance",
      normalized_value: "finance",
      sort_order: 1,
      status: "active",
    },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  auth.user = { tenantId: "tenant-a", role: "ADMIN" };
  vi.mocked(tagManagementApi.listLibraries).mockResolvedValue(libraries);
  vi.mocked(tagManagementApi.listDefinitions).mockImplementation(async (id) =>
    id === 1
      ? [definition]
      : [
          {
            ...definition,
            definition_id: 11,
            bucket_id: 2,
            definition_name: "Content label",
          },
        ]
  );
});

function showTags(tenantId = "tenant-a") {
  return render(
    <App>
      <TagList tenantId={tenantId} />
    </App>
  );
}

it("renders the management cards inline, searches and switches libraries", async () => {
  const user = userEvent.setup();
  showTags();
  expect(await screen.findByText("Department")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  await user.hover(screen.getByText("tagManagement.valueCount"));
  expect(
    await screen.findByText("tagManagement.valueUsage")
  ).toBeInTheDocument();
  const search = screen.getByPlaceholderText(
    "tagManagement.documentDrawer.search"
  );
  await user.type(search, "missing");
  expect(screen.queryByText("Department")).not.toBeInTheDocument();
  await user.clear(search);
  expect(screen.getByText("Department")).toBeInTheDocument();
  expect(screen.getByText("default_resource")).toBeVisible();
  const documents = screen.getByRole("button", {
    name: "tagManagement.libraries.knowledge_content",
  });
  await user.click(documents);
  expect(documents).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText("knowledge_content")).toBeVisible();
  expect(await screen.findByText("Content label")).toBeInTheDocument();
  expect(screen.queryByText("Department")).not.toBeInTheDocument();
  expect(tagManagementApi.listDefinitions).toHaveBeenLastCalledWith(2);
});

it("groups standalone tags, collapses them and reveals search matches", async () => {
  const user = userEvent.setup();
  vi.mocked(tagManagementApi.listDefinitions).mockResolvedValue([
    definition,
    ...["Official", "Featured"].map((name, index) => ({
      ...definition,
      definition_id: 30 + index,
      definition_key: name.toLowerCase(),
      definition_name: name,
      selection_mode: "no_value" as const,
      values: [],
      active_value_count: 0,
    })),
  ]);
  showTags();
  const group = await screen.findByRole("region", {
    name: "tagManagement.documentDrawer.noValue",
  });
  expect(within(group).getByText("2")).toBeVisible();
  expect(within(group).getAllByRole("switch")).toHaveLength(2);
  await user.click(
    within(group).getByRole("button", {
      name: "tagManagement.documentDrawer.noValue",
    })
  );
  expect(screen.queryByText("Official")).toBeNull();
  await user.type(
    screen.getByPlaceholderText("tagManagement.documentDrawer.search"),
    "Official"
  );
  expect(screen.getByRole("switch", { name: "Official" })).toBeVisible();
  expect(screen.queryByRole("switch", { name: "Featured" })).toBeNull();
  expect(screen.getByText("1")).toBeVisible();
});

it("creates a no-value tag and refreshes the inline list", async () => {
  const user = userEvent.setup();
  showTags();
  await user.click(
    await screen.findByRole("button", {
      name: "tagManagement.documentDrawer.addDimension",
    })
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.type(
    screen.getByRole("textbox", { name: "tagManagement.form.definitionName" }),
    "Reviewed"
  );
  await user.click(screen.getByText("tagManagement.form.noValue"));
  vi.mocked(tagManagementApi.listDefinitions).mockResolvedValue([
    definition,
    {
      ...definition,
      definition_id: 12,
      definition_name: "Reviewed",
      definition_key: "reviewed",
      selection_mode: "no_value",
      values: [],
    },
  ]);
  await user.click(
    screen.getByRole("button", { name: "tagManagement.inline.create" })
  );
  await waitFor(() =>
    expect(tagManagementApi.createDefinition).toHaveBeenCalledWith(1, {
      definition_name: "Reviewed",
      selection_mode: "no_value",
      initial_values: [],
    })
  );
  expect(await screen.findByText("Reviewed")).toBeInTheDocument();

  expect(
    await screen.findByText("tagManagement.resourceNoValueHint")
  ).toBeInTheDocument();
  expect(tagManagementApi.listLibraries).toHaveBeenCalledTimes(2);
});

it.each(["single_select", "multi_select"] as const)(
  "creates an empty %s dimension then adds its first value",
  async (mode) => {
    const user = userEvent.setup();
    showTags();
    await user.click(
      await screen.findByRole("button", {
        name: "tagManagement.documentDrawer.addDimension",
      })
    );
    if (mode === "single_select")
      await user.click(screen.getByText("tagManagement.form.singleSelect"));
    expect(
      screen.getByRole("radio", {
        name:
          mode === "single_select"
            ? "tagManagement.form.singleSelect"
            : "tagManagement.form.multiSelect",
      })
    ).toBeChecked();
    await user.type(
      screen.getByRole("textbox", {
        name: "tagManagement.form.definitionName",
      }),
      "Sector"
    );
    expect(
      screen.queryByRole("textbox", {
        name: "tagManagement.form.initialValues",
      })
    ).toBeNull();
    const created = {
      ...definition,
      definition_id: 42,
      definition_name: "Sector",
      definition_key: "sector",
      selection_mode: mode,
      active_value_count: 0,
      values: [],
    };
    vi.mocked(tagManagementApi.createDefinition).mockResolvedValueOnce(created);
    vi.mocked(tagManagementApi.listDefinitions).mockResolvedValue([
      definition,
      created,
    ]);
    await user.click(
      screen.getByRole("button", { name: "tagManagement.inline.create" })
    );
    expect(tagManagementApi.createDefinition).toHaveBeenCalledWith(1, {
      definition_name: "Sector",
      selection_mode: mode,
      initial_values: [],
    });
    const region = await screen.findByRole("region", { name: "Sector" });
    await user.click(
      within(region).getByRole("button", {
        name: "tagManagement.documentDrawer.addValue",
      })
    );
    await user.type(
      within(region).getByRole("textbox", {
        name: "tagManagement.form.displayValue",
      }),
      "Finance{Enter}"
    );
    expect(tagManagementApi.createValue).toHaveBeenCalledWith(1, 42, {
      display_value: "Finance",
    });
  }
);

it("keeps the inline value field open for consecutive additions until cancelled", async () => {
  const user = userEvent.setup();
  showTags();
  await user.click(await screen.findByRole("button", { name: "Department" }));
  await user.click(
    screen.getByRole("button", {
      name: "tagManagement.documentDrawer.addValue",
    })
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  const input = screen.getByRole("textbox", {
    name: "tagManagement.form.displayValue",
  });
  for (const value of ["Sales", "Support"]) {
    await user.type(input, value + "{Enter}");
    await waitFor(() => expect(input).toHaveValue(""));
    expect(input).toHaveFocus();
    expect(tagManagementApi.createValue).toHaveBeenLastCalledWith(1, 10, {
      display_value: value,
    });
  }
  await user.click(screen.getByRole("button", { name: "common.cancel" }));
  expect(input).not.toBeInTheDocument();
  expect(tagManagementApi.createValue).toHaveBeenCalledTimes(2);
});

it("preserves expanded value editing and status actions", async () => {
  const user = userEvent.setup();
  showTags();
  await screen.findByText("Department");
  await user.click(screen.getByRole("button", { name: "Department" }));
  const valueRow = screen.getByRole("group", { name: "Finance" });
  await user.click(
    within(valueRow).getByRole("button", { name: "tagManagement.action.edit" })
  );
  const dialog = screen.getByRole("dialog");
  const input = within(dialog).getByRole("textbox", {
    name: "tagManagement.form.displayValue",
  });
  await user.clear(input);
  await user.type(input, "Operations");
  expect(
    within(dialog).getByRole("button", { name: "common.cancel" })
  ).toBeInTheDocument();
  await user.click(
    within(dialog).getByRole("button", { name: "tagManagement.action.confirm" })
  );
  await waitFor(() =>
    expect(tagManagementApi.updateValue).toHaveBeenCalledWith(1, 10, 20, {
      display_value: "Operations",
    })
  );
  await user.click(screen.getByRole("switch", { name: "Department" }));
  await waitFor(() =>
    expect(tagManagementApi.updateDefinitionStatus).toHaveBeenCalledWith(
      1,
      10,
      { status: "disabled" }
    )
  );
});

it("keeps a readonly list usable and blocks management actions", async () => {
  auth.user.role = "USER";
  showTags();
  await screen.findByText("Department");
  expect(
    screen.queryByRole("button", {
      name: "tagManagement.documentDrawer.addDimension",
    })
  ).not.toBeInTheDocument();
  expect(screen.getByRole("switch", { name: "Department" })).toBeDisabled();
  expect(
    screen.queryByRole("button", { name: "tagManagement.action.edit" })
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "tagManagement.action.delete" })
  ).not.toBeInTheDocument();
  expect(tagManagementApi.createDefinition).not.toHaveBeenCalled();
});

it("never requests or displays the signed-in tenant's labels for another selected tenant", () => {
  showTags("tenant-b");
  expect(
    screen.getByText("tagManagement.currentTenantOnly")
  ).toBeInTheDocument();
  expect(tagManagementApi.listLibraries).not.toHaveBeenCalled();
  expect(tagManagementApi.listDefinitions).not.toHaveBeenCalled();
});

it("shows library failures with retry and handles an empty library list", async () => {
  vi.mocked(tagManagementApi.listLibraries).mockRejectedValueOnce(
    new Error("Library unavailable")
  );
  showTags();
  expect(await screen.findByText("Library unavailable")).toBeInTheDocument();
  vi.mocked(tagManagementApi.listLibraries).mockResolvedValue([]);
  fireEvent.click(screen.getByRole("button", { name: "common.retry" }));
  expect(
    await screen.findByText("tagManagement.empty.noLibraries")
  ).toBeInTheDocument();
  expect(tagManagementApi.listDefinitions).not.toHaveBeenCalled();
});

it("reports definition failures and retries without showing a false empty success", async () => {
  vi.mocked(tagManagementApi.listDefinitions).mockRejectedValueOnce(
    new Error("Definitions unavailable")
  );
  showTags();
  expect(
    await screen.findByText("Definitions unavailable")
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "common.retry" }));
  expect(await screen.findByText("Department")).toBeInTheDocument();
});

it("closes the nested dimension editor when the resource drawer closes", async () => {
  const user = userEvent.setup();
  const props = {
    open: true,
    onClose: vi.fn(),
    bucketId: 1,
    canManage: true,
  };
  const view = render(
    <App>
      <TagDefinitionManagementModal {...props} />
    </App>
  );
  const card = await screen.findByRole("region", { name: "Department" });
  await user.click(
    within(card).getByRole("button", { name: "tagManagement.action.edit" })
  );
  expect(screen.getAllByRole("dialog")).toHaveLength(2);
  view.rerender(
    <App>
      <TagDefinitionManagementModal {...props} open={false} />
    </App>
  );
  view.rerender(
    <App>
      <TagDefinitionManagementModal {...props} />
    </App>
  );
  await waitFor(() => expect(screen.getAllByRole("dialog")).toHaveLength(1));
  expect(await screen.findByText("Department")).toBeInTheDocument();
});

it("removes unused values before deleting a definition", async () => {
  const user = userEvent.setup();
  vi.mocked(tagManagementApi.getDefinitionUsage).mockResolvedValue({
    definition_id: 10,
    active_value_count: 1,
    active_usage_count: 0,
    value_capacity: 1000,
  });
  vi.mocked(tagManagementApi.deleteValue).mockResolvedValue({ success: true });
  vi.mocked(tagManagementApi.deleteDefinition).mockResolvedValue({
    success: true,
  });
  showTags();
  const row = await screen.findByRole("region", { name: "Department" });
  await user.click(
    within(row).getByRole("button", { name: "tagManagement.action.delete" })
  );
  // The confirmation discloses that the values go away with the definition.
  expect(
    await screen.findByText("tagManagement.confirm.deleteDefinitionWithValues")
  ).toBeInTheDocument();
  await user.click(
    screen.getByRole("button", { name: "tagManagement.action.confirm" })
  );
  await waitFor(() =>
    expect(tagManagementApi.deleteValue).toHaveBeenCalledWith(1, 10, 20)
  );
  await waitFor(() =>
    expect(tagManagementApi.deleteDefinition).toHaveBeenCalledWith(1, 10)
  );
  expect(
    vi.mocked(tagManagementApi.deleteValue).mock.invocationCallOrder[0]
  ).toBeLessThan(
    vi.mocked(tagManagementApi.deleteDefinition).mock.invocationCallOrder[0]
  );
  expect(
    await screen.findByText("tagManagement.message.definitionDeleted")
  ).toBeInTheDocument();
});

it("keeps a definition that is still assigned to resources", async () => {
  const user = userEvent.setup();
  vi.mocked(tagManagementApi.getDefinitionUsage).mockResolvedValue({
    definition_id: 10,
    active_value_count: 1,
    active_usage_count: 3,
    value_capacity: 1000,
  });
  showTags();
  const row = await screen.findByRole("region", { name: "Department" });
  await user.click(
    within(row).getByRole("button", { name: "tagManagement.action.delete" })
  );
  await user.click(
    screen.getByRole("button", { name: "tagManagement.action.confirm" })
  );
  expect(
    await screen.findByText("tagManagement.message.definitionInUse")
  ).toBeInTheDocument();
  expect(tagManagementApi.deleteValue).not.toHaveBeenCalled();
  expect(tagManagementApi.deleteDefinition).not.toHaveBeenCalled();
  expect(screen.getByText("Department")).toBeInTheDocument();
});

it("maps a backend definition conflict payload to a localized message", async () => {
  const user = userEvent.setup();
  // A stale list with no loaded values cannot cascade, so the backend
  // rejects the definition delete and the panel must not dump raw JSON.
  vi.mocked(tagManagementApi.getDefinitionUsage).mockResolvedValue({
    definition_id: 10,
    active_value_count: 0,
    active_usage_count: 0,
    value_capacity: 1000,
  });
  vi.mocked(tagManagementApi.deleteValue).mockResolvedValue({ success: true });
  vi.mocked(tagManagementApi.deleteDefinition).mockRejectedValue(
    new ApiError(409, "Request failed: 409", null, {
      message: {
        message:
          "Cannot delete a tag definition with values or active assignments",
        details: {
          definition_id: 10,
          active_value_count: 1,
          active_usage_count: 2,
        },
      },
    })
  );
  showTags();
  const row = await screen.findByRole("region", { name: "Department" });
  await user.click(
    within(row).getByRole("button", { name: "tagManagement.action.delete" })
  );
  await user.click(
    screen.getByRole("button", { name: "tagManagement.action.confirm" })
  );
  expect(
    await screen.findByText("tagManagement.message.definitionInUse")
  ).toBeInTheDocument();
  expect(
    screen.queryByText(/Cannot delete a tag definition/)
  ).not.toBeInTheDocument();
});

it("maps a definition conflict raised by leftover values to a values hint", async () => {
  const user = userEvent.setup();
  // The stale list cannot cascade an unseen value, so the backend 409 fires
  // with zero assignments; the toast must guide a refresh instead of asking
  // the user to remove assignments that do not exist.
  vi.mocked(tagManagementApi.getDefinitionUsage).mockResolvedValue({
    definition_id: 10,
    active_value_count: 0,
    active_usage_count: 0,
    value_capacity: 1000,
  });
  vi.mocked(tagManagementApi.deleteValue).mockResolvedValue({ success: true });
  vi.mocked(tagManagementApi.deleteDefinition).mockRejectedValue(
    new ApiError(409, "Request failed: 409", null, {
      message: {
        message:
          "Cannot delete a tag definition with values or active assignments",
        details: {
          definition_id: 10,
          active_value_count: 1,
          active_usage_count: 0,
        },
      },
    })
  );
  showTags();
  const row = await screen.findByRole("region", { name: "Department" });
  await user.click(
    within(row).getByRole("button", { name: "tagManagement.action.delete" })
  );
  await user.click(
    screen.getByRole("button", { name: "tagManagement.action.confirm" })
  );
  expect(
    await screen.findByText("tagManagement.message.definitionHasValues")
  ).toBeInTheDocument();
  expect(
    screen.queryByText(/tagManagement.message.definitionInUse/)
  ).not.toBeInTheDocument();
});

it("maps a backend value conflict payload to a localized message", async () => {
  const user = userEvent.setup();
  vi.mocked(tagManagementApi.deleteValue).mockRejectedValue(
    new ApiError(409, "Request failed: 409", null, {
      message: {
        message: "Cannot delete a tag value that is in use",
        details: { value_id: 20, active_usage_count: 2 },
      },
    })
  );
  showTags();
  await screen.findByText("Department");
  await user.click(screen.getByRole("button", { name: "Department" }));
  const valueRow = screen.getByRole("group", { name: "Finance" });
  await user.click(
    within(valueRow).getByRole("button", {
      name: "tagManagement.action.delete",
    })
  );
  await user.click(
    screen.getByRole("button", { name: "tagManagement.action.confirm" })
  );
  expect(
    await screen.findByText("tagManagement.message.valueInUse")
  ).toBeInTheDocument();
  expect(
    screen.queryByText(/Cannot delete a tag value/)
  ).not.toBeInTheDocument();
});

it("maps a stale definition 404 to a localized message", async () => {
  const user = userEvent.setup();
  vi.mocked(tagManagementApi.getDefinitionUsage).mockResolvedValue({
    definition_id: 10,
    active_value_count: 0,
    active_usage_count: 0,
    value_capacity: 1000,
  });
  vi.mocked(tagManagementApi.deleteValue).mockResolvedValue({ success: true });
  vi.mocked(tagManagementApi.deleteDefinition).mockRejectedValue(
    new ApiError(404, "Tag definition not found", null, {
      message: "Tag definition not found",
    })
  );
  showTags();
  const row = await screen.findByRole("region", { name: "Department" });
  await user.click(
    within(row).getByRole("button", { name: "tagManagement.action.delete" })
  );
  await user.click(
    screen.getByRole("button", { name: "tagManagement.action.confirm" })
  );
  expect(
    await screen.findByText("tagManagement.message.definitionNotFound")
  ).toBeInTheDocument();
  expect(
    screen.queryByText("Tag definition not found")
  ).not.toBeInTheDocument();
});

it("maps a stale value 404 to a localized message", async () => {
  const user = userEvent.setup();
  vi.mocked(tagManagementApi.deleteValue).mockRejectedValue(
    new ApiError(404, "Tag value not found", null, {
      message: "Tag value not found",
    })
  );
  showTags();
  await screen.findByText("Department");
  await user.click(screen.getByRole("button", { name: "Department" }));
  const valueRow = screen.getByRole("group", { name: "Finance" });
  await user.click(
    within(valueRow).getByRole("button", {
      name: "tagManagement.action.delete",
    })
  );
  await user.click(
    screen.getByRole("button", { name: "tagManagement.action.confirm" })
  );
  expect(
    await screen.findByText("tagManagement.message.valueNotFound")
  ).toBeInTheDocument();
  expect(screen.queryByText("Tag value not found")).not.toBeInTheDocument();
});

function ManagedFilter({ documents }: { documents: boolean }) {
  const { data } = useTagDefinitions(documents ? 2 : 1);
  return (
    <GroupedTagFilter
      label="Filter"
      title="Tags"
      documentTags={documents}
      definitions={data ?? []}
      value={[{ definition_id: documents ? 11 : 10, value_ids: [20] }]}
      onChange={vi.fn()}
    />
  );
}

it.each([true, false])(
  "manages the filter's library and reloads after closing (documents=%s)",
  async (documents) => {
    const user = userEvent.setup();
    render(
      <App>
        <TagManagementProvider>
          <ManagedFilter documents={documents} />
        </TagManagementProvider>
      </App>
    );
    const trigger = screen.getByRole("button", { name: /Filter/ });
    await user.click(trigger);
    const action = await screen.findByRole("button", {
      name: "tagManagement.action.manageDefinitions",
    });
    expect(action.closest("header")).toBeInTheDocument();
    await user.click(action);
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    const close = await screen.findByRole("button", { name: "common.close" });
    await waitFor(() =>
      expect(tagManagementApi.listDefinitions).toHaveBeenCalledTimes(2)
    );
    expect(tagManagementApi.listDefinitions).toHaveBeenLastCalledWith(
      documents ? 2 : 1
    );
    await user.click(close);
    await waitFor(() =>
      expect(tagManagementApi.listDefinitions).toHaveBeenCalledTimes(3)
    );
    expect(trigger).toHaveTextContent("1");
  }
);

it("keeps filters available without tag management permissions", async () => {
  auth.user.role = "USER";
  const user = userEvent.setup();
  render(
    <App>
      <TagManagementProvider>
        <ManagedFilter documents={false} />
      </TagManagementProvider>
    </App>
  );
  await user.click(screen.getByRole("button", { name: /Filter/ }));
  expect(await screen.findByText("default_resource")).toBeInTheDocument();
  expect(
    screen.queryByText("tagManagement.action.manageDefinitions")
  ).toBeNull();
  expect(tagManagementApi.listLibraries).not.toHaveBeenCalled();
});
