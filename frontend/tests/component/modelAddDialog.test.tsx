// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { ModelAddDialog } from "../../app/[locale]/models/components/model/ModelAddDialog";

vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { tenantId: "tenant-1" } }),
}));

// The outlet owns the LLM form. Keep its model type selector to enter the custom-model flow.
vi.mock(
  "../../app/[locale]/models/components/model/ModelOutletAddForm",
  () => ({
    ModelOutletAddForm: ({ typeControl }: { typeControl: ReactNode }) =>
      typeControl,
  })
);

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    i18n: { language: "en" },
    t: (key: string, options?: { defaultValue?: string }) =>
      options?.defaultValue ?? key,
  }),
}));

const createManageTenantModel = vi.fn().mockResolvedValue(undefined);
const addCustomModel = vi.fn().mockResolvedValue(undefined);

vi.mock("@/services/modelService", () => ({
  modelService: {
    createManageTenantModel: (...args: unknown[]) =>
      createManageTenantModel(...args),
    addCustomModel: (...args: unknown[]) => addCustomModel(...args),
    getFullCatalog: vi.fn().mockResolvedValue({ catalog: { providers: [] } }),
    verifyModelConfigConnectivity: vi
      .fn()
      .mockResolvedValue({ connectivity: true }),
    suggestCapacity: vi.fn().mockResolvedValue(undefined),
  },
  ModelError: class ModelError extends Error {},
}));

function renderDialog(props?: { tenantId?: string }) {
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity } },
  });
  client.setQueryData(["resource-grant-config", "model"], {
    actions: [{ code: "use", name_en: "Can use" }],
    scopes: [],
    default_action: "use",
  });
  client.setQueryData(
    ["resource-grant-group-tree", "tenant-1"],
    [{ group_id: 7, group_name: "Sales" }]
  );
  return render(
    <QueryClientProvider client={client}>
      <App>
        <ModelAddDialog
          isOpen
          onClose={vi.fn()}
          onSuccess={vi.fn()}
          {...props}
        />
      </App>
    </QueryClientProvider>
  );
}

async function fillAndProbe(user: ReturnType<typeof userEvent.setup>) {
  // Default provider is the custom one: name + Base URL unlock the probe.
  await user.type(
    screen.getByPlaceholderText("Qwen/Qwen3-8B"),
    "Qwen/Qwen3-8B"
  );
  await user.type(
    screen.getByPlaceholderText("https://api.example.com/v1"),
    "https://api.example.com/v1"
  );
  await user.click(screen.getByRole("button", { name: "检测连通性" }));
  await waitFor(() =>
    expect(screen.getByText("可用", { exact: true })).toBeInTheDocument()
  );
}

it("routes tenant creates through the manage endpoint", async () => {
  const user = userEvent.setup();
  renderDialog({ tenantId: "tenant-1" });
  expect(
    screen.getByRole("radio", { name: "resourceGrant.tenantPublic" })
  ).toBeChecked();
  const preview = await screen.findByRole("checkbox", { name: "Sales" });
  expect(preview).toBeDisabled();
  expect(preview).toBeChecked();
  await user.click(
    screen.getByRole("radio", { name: "resourceGrant.specificGroups" })
  );
  await user.click(await screen.findByRole("checkbox", { name: "Sales" }));
  expect(createManageTenantModel).not.toHaveBeenCalled();

  await fillAndProbe(user);
  await user.click(screen.getByRole("button", { name: "添加模型" }));

  await waitFor(() => expect(createManageTenantModel).toHaveBeenCalledOnce());
  expect(createManageTenantModel.mock.calls[0][0]).toMatchObject({
    tenantId: "tenant-1",
    name: "Qwen/Qwen3-8B",
    type: "llm",
    grant: { scope: "groups", items: [{ group_id: 7, action: "use" }] },
    url: "https://api.example.com/v1",
  });
  expect(addCustomModel).not.toHaveBeenCalled();
});

it("keeps personal creates on the custom-model endpoint", async () => {
  const user = userEvent.setup();
  renderDialog();
  await user.click(screen.getByRole("combobox"));
  await user.click(await screen.findByRole("option", { name: "rerank" }));
  expect(
    screen.getByRole("radio", { name: "resourceGrant.tenantPublic" })
  ).toBeChecked();
  await fillAndProbe(user);
  await user.click(screen.getByRole("button", { name: "添加模型" }));

  await waitFor(() => expect(addCustomModel).toHaveBeenCalledOnce());
  expect(addCustomModel.mock.calls[0][0]).toMatchObject({
    name: "Qwen/Qwen3-8B",
    type: "rerank",
  });
  expect(addCustomModel.mock.calls[0][0].grant).toBeUndefined();
  expect(createManageTenantModel).not.toHaveBeenCalled();
});
