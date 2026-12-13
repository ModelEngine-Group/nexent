// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { App, Drawer } from "antd";
import { useState } from "react";

import { ModelEditDialog } from "../../app/[locale]/models/components/model/ModelEditDialog";
import type { ModelOption } from "@/types/modelConfig";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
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

  await user.click(screen.getByRole("combobox"));
  await user.click(await screen.findByRole("option", { name: "rerank" }));
  await user.click(screen.getByRole("button", { name: "保存" }));

  await waitFor(() => expect(updateManageTenantModel).toHaveBeenCalledOnce());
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

  await user.click(screen.getByRole("button", { name: "保存" }));

  await waitFor(() => expect(updateSingleModel).toHaveBeenCalledOnce());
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
