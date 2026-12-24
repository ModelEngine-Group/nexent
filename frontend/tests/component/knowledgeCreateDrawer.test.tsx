// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App, ConfigProvider, Drawer } from "antd";
import { useState } from "react";
import { expect, test, vi } from "vitest";
import type { GrantDraft } from "@/types/resourceGrant";
import DataConfigWrapper from "@/app/knowledges/KnowledgeBaseConfiguration";

// The root provider disables drawer mask dismissal globally; the create
// drawer opts back in per instance, mirroring the production defaults.
const knowledgeBaseService = vi.hoisted(() => ({
  getKnowledgeBasesInfo: vi.fn(async () => ({ knowledgeBases: [], total: 0 })),
  getAllFiles: vi.fn(async () => ({ documents: [], total: 0 })),
  uploadDocuments: vi.fn(),
  deleteDocument: vi.fn(),
  createKnowledgeBase: vi.fn(),
  deleteKnowledgeBase: vi.fn(),
  previewBoundAgents: vi.fn(async () => ({ agents: [] })),
  testDataMateConnection: vi.fn(),
  syncDataMateAndCreateRecords: vi.fn(),
  checkKnowledgeBaseNameExists: vi.fn(async () => false),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/hooks/useConfig", () => ({
  useConfig: () => ({
    data: { app: {}, models: {} },
    config: { app: {}, models: {} },
    modelConfig: { embedding: { displayName: "Configured embedding" } },
    refetch: vi.fn(async () => ({ data: { app: {}, models: {} } })),
    updateConfig: vi.fn(async () => {}),
    saveConfig: vi.fn(async () => {}),
    invalidateConfig: vi.fn(async () => {}),
  }),
}));
vi.mock("@/hooks/model/useModelList", () => ({
  useModelList: () => ({
    models: [],
    isSuccess: true,
    isFetching: false,
    refetch: vi.fn(async () => ({ data: [] })),
  }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { tenantId: "tenant-1" } }),
}));
vi.mock("@/services/knowledgeBaseService", () => ({
  default: knowledgeBaseService,
}));
vi.mock("@/services/quotaService", () => ({
  default: { getQuotaUsage: vi.fn(async () => ({})) },
}));
vi.mock("@/services/knowledgeBasePollingService", () => ({
  default: {
    stopAllPolling: vi.fn(),
    setActiveKnowledgeBase: vi.fn(),
    triggerKnowledgeBaseListUpdate: vi.fn(),
    triggerDocumentsUpdate: vi.fn(),
  },
}));
vi.mock("@/app/knowledges/components/knowledge/KnowledgeBaseList", () => ({
  default: function MockKnowledgeBaseList({
    onCreateNew,
  }: {
    onCreateNew: () => void;
  }) {
    const [sidebarOpen, setSidebarOpen] = useState(true);
    return (
      <div>
        <button onClick={onCreateNew}>open-create-drawer</button>
        {/* Mirrors the file preview and tag sidebars rendered by the knowledge
            page: a plain drawer without its own mask override. */}
        <Drawer
          title="Page sidebar"
          open={sidebarOpen}
          onClose={() => setSidebarOpen(false)}
        >
          <button>Inside sidebar</button>
        </Drawer>
      </div>
    );
  },
}));
vi.mock("@/app/knowledges/components/document/DocumentList", () => ({
  default: ({
    onEditEmbeddingModel,
    onEmbeddingModelChange,
    onFileSelect,
    onGrantChange,
  }: {
    onEmbeddingModelChange: (name: string) => void;
    onFileSelect: (files: File[]) => void;
    onGrantChange: (value: GrantDraft | undefined) => void;
    onEditEmbeddingModel?: (model: {
      id: number;
      type?: string;
      displayName?: string;
    }) => void;
  }) => (
    <>
      <button
        onClick={() => {
          onEmbeddingModelChange("Test model::embedding");
          onFileSelect([new File(["example"], "example.txt")]);
        }}
      >
        set-required-fields
      </button>
      <button onClick={() => onGrantChange({ scope: "groups", items: [] })}>
        select-no-groups
      </button>
      <button
        onClick={() =>
          onGrantChange({
            scope: "groups",
            items: [
              { group_id: 1, group_name: "A", group_path: "A", action: "view" },
            ],
          })
        }
      >
        select-group
      </button>
      <button onClick={() => onGrantChange(undefined)}>private</button>
      <button
        onClick={() =>
          onEditEmbeddingModel?.({ id: 4, type: "embedding", displayName: "M" })
        }
      >
        edit-embedding-model
      </button>
    </>
  ),
}));
vi.mock("@/components/knowledge-base/KnowledgeBaseDeleteNotice", () => ({
  default: () => null,
}));
vi.mock("@/components/model/ModelEditDialog", () => ({
  ModelEditDialog: () => null,
}));

function renderKnowledgePage() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <ConfigProvider drawer={{ mask: { closable: false } }}>
        <App>
          <DataConfigWrapper isActive />
        </App>
      </ConfigProvider>
    </QueryClientProvider>
  );
}

async function openCreateDrawer() {
  fireEvent.click(screen.getByRole("button", { name: "open-create-drawer" }));
  await waitFor(() =>
    expect(screen.getByText("document.title.createNew")).toBeVisible()
  );
}

// Scope the mask to the drawer showing the given title; several drawers can
// be open at once and each owns its own mask element.
const maskOf = (title: string) =>
  screen
    .getByText(title)
    .closest(".ant-drawer")!
    .querySelector(".ant-drawer-mask")!;

test("requires a selection only in group mode and resets access on reopen", async () => {
  renderKnowledgePage();
  await openCreateDrawer();
  const click = (name: string) =>
    fireEvent.click(screen.getByRole("button", { name }));
  const submit = () =>
    screen.getByRole("button", { name: "knowledgeBase.create.submit" });
  click("set-required-fields");
  expect(submit()).toBeEnabled();
  click("select-no-groups");
  expect(submit()).toBeDisabled();
  click("select-group");
  expect(submit()).toBeEnabled();
  click("select-no-groups");
  click("private");
  expect(submit()).toBeEnabled();
  click("select-no-groups");
  click("common.cancel");
  await waitFor(() =>
    expect(screen.queryByText("document.title.createNew")).toBeNull()
  );
  await openCreateDrawer();
  click("set-required-fields");
  expect(submit()).toBeEnabled();
});

test("keeps the create drawer open on mask click and closes from Cancel", async () => {
  renderKnowledgePage();
  await openCreateDrawer();

  fireEvent.click(maskOf("document.title.createNew"));
  expect(screen.getByText("document.title.createNew")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "common.cancel" }));
  await waitFor(() =>
    expect(screen.queryByText("document.title.createNew")).toBeNull()
  );
});

test("keeps the create drawer open from the mask while the model editor is active", async () => {
  renderKnowledgePage();
  await openCreateDrawer();

  fireEvent.click(screen.getByRole("button", { name: "edit-embedding-model" }));
  fireEvent.click(maskOf("document.title.createNew"));
  await waitFor(() =>
    expect(screen.getByText("document.title.createNew")).toBeVisible()
  );

  // The existing cancel logic remains reachable through the footer button.
  fireEvent.click(screen.getByRole("button", { name: "common.cancel" }));
  await waitFor(() =>
    expect(screen.queryByText("document.title.createNew")).toBeNull()
  );
});

test("closes the other knowledge page sidebars from the mask", async () => {
  renderKnowledgePage();
  await waitFor(() =>
    expect(screen.getByRole("dialog", { name: "Page sidebar" })).toBeVisible()
  );

  // Clicking inside the sidebar must not dismiss it.
  fireEvent.click(screen.getByRole("button", { name: "Inside sidebar" }));
  expect(screen.getByRole("dialog", { name: "Page sidebar" })).toBeVisible();

  const mask = screen
    .getByText("Page sidebar")
    .closest(".ant-drawer")!
    .querySelector(".ant-drawer-mask")!;
  fireEvent.click(mask);
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Page sidebar" })).toBeNull()
  );
});
