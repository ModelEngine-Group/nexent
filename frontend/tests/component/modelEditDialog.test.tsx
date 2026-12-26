// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  fireEvent,
  render as renderView,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { App, Drawer } from "antd";
import { useState, type ReactElement } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { ModelEditDialog } from "../../app/[locale]/models/components/model/ModelEditDialog";
import type { ModelOption } from "@/types/modelConfig";

vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { tenantId: "tenant-1" } }),
}));
const grants = vi.hoisted(() => ({
  getResourceGrants: vi.fn(async () => ({
    scope: "all",
    items: [] as unknown[],
  })),
  fetchGroupTree: vi.fn(async () => [
    { group_id: 1, group_name: "Sales" },
    { group_id: 2, group_name: "Engineering" },
  ]),
}));
vi.mock("@/services/resourceGrantService", async (original) => ({
  ...(await original<typeof import("@/services/resourceGrantService")>()),
  getResourceGrants: grants.getResourceGrants,
  getGrantConfig: async () => ({
    default_action: "use",
    actions: [{ code: "use", name_en: "Can use" }],
    scopes: [{ code: "all" }, { code: "groups" }],
  }),
}));
vi.mock("@/services/groupService", () => ({
  fetchGroupTree: grants.fetchGroupTree,
}));

function render(ui: ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  return renderView(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>
  );
}

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    i18n: { language: "en" },
    t: (key: string, options?: { defaultValue?: string }) =>
      options?.defaultValue ?? key,
  }),
}));

const updateManageTenantModel = vi.fn().mockResolvedValue(undefined);
const updateSingleModel = vi.fn().mockResolvedValue(undefined);

vi.mock("@/services/modelService", () => ({
  modelService: {
    updateManageTenantModel: (...args: unknown[]) =>
      updateManageTenantModel(...args),
    updateSingleModel: (...args: unknown[]) => updateSingleModel(...args),
    verifyModelConfigConnectivity: vi
      .fn()
      .mockResolvedValue({ connectivity: false }),
    suggestCapacity: vi.fn().mockResolvedValue(undefined),
  },
  ModelError: class ModelError extends Error {},
}));

const llmModel: ModelOption = {
  id: 42,
  name: "Qwen/Qwen2.5-32B-Instruct",
  displayName: "Qwen2.5",
  source: "silicon",
  type: "llm",
  maxTokens: 4096,
  apiKey: "",
  apiUrl: "https://api.siliconflow.cn/v1/",
};

function renderDialog(props?: {
  model?: ModelOption | null;
  tenantId?: string;
}) {
  return render(
    <App>
      <ModelEditDialog
        model={props?.model === undefined ? llmModel : props.model}
        tenantId={props?.tenantId}
        onClose={vi.fn()}
        onSuccess={vi.fn()}
      />
    </App>
  );
}

it("routes tenant edits through the manage endpoint and persists a retyped model_type", async () => {
  const user = userEvent.setup();
  renderDialog({ tenantId: "tenant-1" });
  expect(
    screen.queryByRole("radio", { name: "resourceGrant.tenantPublic" })
  ).not.toBeInTheDocument();
  expect(grants.getResourceGrants).not.toHaveBeenCalled();

  await user.click(screen.getByRole("combobox"));
  await user.click(await screen.findByRole("option", { name: "rerank" }));
  await user.click(screen.getByRole("button", { name: "保存" }));

  await waitFor(() => expect(updateManageTenantModel).toHaveBeenCalledOnce());
  expect(updateManageTenantModel.mock.calls[0][0]).not.toHaveProperty("grant");
  expect(updateManageTenantModel.mock.calls[0][0]).toMatchObject({
    tenantId: "tenant-1",
    currentDisplayName: "Qwen2.5",
    type: "rerank",
  });
  expect(updateSingleModel).not.toHaveBeenCalled();
});

it("omits model_type when the type is unchanged in a tenant edit", async () => {
  const user = userEvent.setup();
  renderDialog({ tenantId: "tenant-1" });

  await user.click(screen.getByRole("button", { name: "保存" }));

  await waitFor(() => expect(updateManageTenantModel).toHaveBeenCalledOnce());
  expect(updateManageTenantModel.mock.calls[0][0]).not.toHaveProperty("type");
  expect(updateSingleModel).not.toHaveBeenCalled();
});

it("keeps personal edits on the single-model endpoint", async () => {
  const user = userEvent.setup();
  renderDialog();
  expect(
    await screen.findByRole("radio", { name: "resourceGrant.tenantPublic" })
  ).toBeChecked();
  expect(await screen.findByRole("checkbox", { name: "Sales" })).toBeDisabled();
  expect(screen.getByRole("checkbox", { name: "Sales" })).toBeChecked();

  await user.click(screen.getByRole("button", { name: "保存" }));

  await waitFor(() => expect(updateSingleModel).toHaveBeenCalledOnce());
  expect(updateSingleModel.mock.calls[0][0]).not.toHaveProperty("grant");
  expect(updateSingleModel.mock.calls[0][0]).toMatchObject({
    currentDisplayName: "Qwen2.5",
  });
  expect(updateManageTenantModel).not.toHaveBeenCalled();
});

it("opens embedding settings over a drawer and saves the shared model configuration", async () => {
  const model: ModelOption = {
    ...llmModel,
    id: 8,
    name: "BAAI/bge-m3",
    displayName: "BAAI/bge-m3",
    type: "embedding",
    maxTokens: 1024,
    expectedChunkSize: 1024,
    maximumChunkSize: 1792,
    chunkingBatchSize: 10,
  };
  const onSuccess = vi.fn();

  function DrawerWithEditor() {
    const [container, setContainer] = useState<HTMLDivElement | null>(null);
    const [open, setOpen] = useState(true);
    return (
      <App>
        <Drawer open title="Create knowledge base">
          <input aria-label="Knowledge base name" defaultValue="Draft" />
          <div ref={setContainer} data-testid="model-editor-container" />
          {container && open && (
            <ModelEditDialog
              model={model}
              portalContainer={container}
              defaultAdvancedOpen
              onSuccess={onSuccess}
              onClose={() => setOpen(false)}
            />
          )}
        </Drawer>
      </App>
    );
  }

  render(<DrawerWithEditor />);
  const host = screen.getByTestId("model-editor-container");
  const editor = await within(host).findByRole("dialog", { name: "编辑模型" });
  fireEvent.change(within(editor).getByDisplayValue("10"), {
    target: { value: "12" },
  });
  fireEvent.click(within(editor).getByRole("button", { name: "保存" }));

  await waitFor(() => expect(onSuccess).toHaveBeenCalledOnce());
  expect(updateSingleModel).toHaveBeenCalledWith(
    expect.objectContaining({
      currentDisplayName: "BAAI/bge-m3",
      chunkingBatchSize: 12,
    })
  );
  expect(
    screen.getByRole("textbox", { name: "Knowledge base name" })
  ).toHaveValue("Draft");
});

it("ME-04 migration failures use the existing edit dialog with an inline warning", () => {
  renderDialog({ model: { ...llmModel, migrationStatus: "failed" } });
  expect(screen.getByRole("alert")).toHaveTextContent(
    "modelMigration.failedHint"
  );
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
  expect(
    screen.queryByText("modelMigration.reviewTitle")
  ).not.toBeInTheDocument();
});

it("shows a safe placeholder and preserves the saved key when untouched", async () => {
  const user = userEvent.setup();
  renderDialog({ model: { ...llmModel, hasApiKey: true } });
  const input = screen.getByPlaceholderText("********");
  expect(input).toHaveValue("");
  await user.click(screen.getByRole("button", { name: "保存" }));
  await waitFor(() => expect(updateSingleModel).toHaveBeenCalledOnce());
  expect(updateSingleModel.mock.calls[0][0]).not.toHaveProperty("apiKey");
});

it("submits an explicitly entered replacement key", async () => {
  const user = userEvent.setup();
  renderDialog({ model: { ...llmModel, hasApiKey: true } });
  await user.type(
    screen.getByPlaceholderText("********"),
    "replacement-fixture"
  );
  await user.click(screen.getByRole("button", { name: "保存" }));
  await waitFor(() => expect(updateSingleModel).toHaveBeenCalledOnce());
  expect(updateSingleModel.mock.calls[0][0]).toHaveProperty(
    "apiKey",
    "replacement-fixture"
  );
});

it("edits model use inline and submits only the selected group ids and use action", async () => {
  renderDialog();
  fireEvent.click(
    await screen.findByRole("radio", { name: "resourceGrant.specificGroups" })
  );
  expect(
    await screen.findByRole("checkbox", { name: "Sales" })
  ).toBeInTheDocument();
  expect(grants.fetchGroupTree).toHaveBeenCalledWith("tenant-1");
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
  expect(
    screen.getByRole("columnheader", { name: "resourceGrant.permission" })
  ).toBeInTheDocument();
  expect(screen.queryByText("resourceGrant.batchPermission")).toBeNull();
  expect(screen.queryByText("resourceGrant.apply")).toBeNull();
  const access = within(
    screen.getByRole("region", { name: "resourceGrant.scope" })
  );
  expect(access.queryByRole("combobox")).toBeNull();
  fireEvent.click(access.getAllByRole("checkbox")[0]);
  expect(access.getByRole("checkbox", { name: "Sales" })).toBeChecked();
  expect(access.getByRole("checkbox", { name: "Engineering" })).toBeChecked();
  fireEvent.change(access.getByPlaceholderText("resourceGrant.search"), {
    target: { value: "sales" },
  });
  expect(access.queryByRole("checkbox", { name: "Engineering" })).toBeNull();
  fireEvent.click(access.getByRole("checkbox", { name: "Sales" }));
  fireEvent.click(
    access.getByRole("radio", { name: "resourceGrant.tenantPublic" })
  );
  expect(access.queryByPlaceholderText("resourceGrant.search")).toBeNull();
  expect(access.getByRole("checkbox", { name: "Sales" })).toBeChecked();
  expect(access.getByRole("checkbox", { name: "Sales" })).toBeDisabled();
  fireEvent.click(
    access.getByRole("radio", { name: "resourceGrant.specificGroups" })
  );
  expect(
    await access.findByRole("checkbox", { name: "Engineering" })
  ).toBeChecked();
  expect(updateSingleModel).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "保存" }));
  await waitFor(() => expect(updateSingleModel).toHaveBeenCalledOnce());
  expect(updateSingleModel.mock.calls[0][0].grant).toEqual({
    scope: "groups",
    items: [{ group_id: 2, action: "use" }],
  });
});

it("loads a restricted model and can explicitly restore everyone", async () => {
  grants.getResourceGrants.mockResolvedValueOnce({
    scope: "groups",
    items: [
      { group_id: 1, group_name: "Sales", group_path: "Sales", action: "use" },
    ],
  });
  renderDialog();
  expect(await screen.findByRole("checkbox", { name: "Sales" })).toBeChecked();
  expect(grants.getResourceGrants).toHaveBeenCalledWith(
    "model",
    "42",
    "tenant-1"
  );
  fireEvent.click(
    screen.getByRole("radio", { name: "resourceGrant.tenantPublic" })
  );
  fireEvent.click(screen.getByRole("button", { name: "保存" }));
  await waitFor(() => expect(updateSingleModel).toHaveBeenCalledOnce());
  expect(updateSingleModel.mock.calls[0][0].grant).toEqual({
    scope: "all",
    items: [],
  });
});

it("does not assume everyone when loading stored grants fails", async () => {
  grants.getResourceGrants.mockRejectedValueOnce(new Error("unavailable"));
  renderDialog();
  expect(
    await screen.findByText("resourceGrant.loadFailed")
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("radio", { name: "resourceGrant.tenantPublic" })
  ).toBeNull();
  fireEvent.click(screen.getByText("resourceGrant.retry"));
  expect(
    await screen.findByRole("radio", { name: "resourceGrant.tenantPublic" })
  ).toBeChecked();
  expect(updateSingleModel).not.toHaveBeenCalled();
});
