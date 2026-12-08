// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { App, ConfigProvider } from "antd";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { KnowledgeBase } from "@/types/knowledgeBase";
import DataConfigWrapper from "@/app/knowledges/KnowledgeBaseConfiguration";

const knowledgeBaseService = vi.hoisted(() => ({
  getKnowledgeBasesInfo: vi.fn(),
  getKnowledgeBase: vi.fn(),
  getAllFiles: vi.fn(),
  uploadDocuments: vi.fn(),
  deleteDocument: vi.fn(),
  createKnowledgeBase: vi.fn(),
  deleteKnowledgeBase: vi.fn(),
  previewBoundAgents: vi.fn(),
  testDataMateConnection: vi.fn(),
  syncDataMateAndCreateRecords: vi.fn(),
  checkKnowledgeBaseNameExists: vi.fn(),
}));

// The page reads the address on every render, like the router does after a
// native history update.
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
  default: ({
    knowledgeBases,
    onClick,
  }: {
    knowledgeBases: KnowledgeBase[];
    onClick: (knowledgeBase: KnowledgeBase) => void;
  }) => (
    <div>
      {knowledgeBases.map((knowledgeBase) => (
        <button key={knowledgeBase.id} onClick={() => onClick(knowledgeBase)}>
          open-{knowledgeBase.id}
        </button>
      ))}
    </div>
  ),
}));
vi.mock("@/app/knowledges/components/document/DocumentList", () => ({
  default: ({ knowledgeBaseId }: { knowledgeBaseId: string }) => (
    <div>document-list:{knowledgeBaseId}</div>
  ),
}));
vi.mock("@/components/knowledge-base/KnowledgeBaseDeleteNotice", () => ({
  default: () => null,
}));
vi.mock("@/components/model/ModelEditDialog", () => ({
  ModelEditDialog: () => null,
}));

const first: KnowledgeBase = {
  id: "kb-1",
  name: "Knowledge 1",
  source: "nexent",
} as KnowledgeBase;
const second: KnowledgeBase = {
  id: "kb-2",
  name: "Knowledge 2",
  source: "nexent",
} as KnowledgeBase;

function buildPage() {
  return (
    <ConfigProvider>
      <App>
        <DataConfigWrapper isActive />
      </App>
    </ConfigProvider>
  );
}

// A fresh element is needed per rerender: React skips updating an element it
// rendered unchanged.
function renderKnowledgePage() {
  const view = render(buildPage());
  return { ...view, rerenderPage: () => view.rerender(buildPage()) };
}

beforeEach(() => {
  window.history.replaceState(null, "", "/");
  knowledgeBaseService.getKnowledgeBasesInfo.mockResolvedValue({
    knowledgeBases: [first, second],
    total: 2,
  });
  knowledgeBaseService.getKnowledgeBase.mockResolvedValue(null);
  knowledgeBaseService.getAllFiles.mockResolvedValue([]);
});

afterEach(() => {
  window.history.replaceState(null, "", "/");
});

test("keeps the open knowledge base in the address until the user goes back", async () => {
  renderKnowledgePage();

  expect(
    await screen.findByRole("button", { name: "open-kb-1" })
  ).toBeVisible();
  expect(window.location.search).toBe("");

  fireEvent.click(screen.getByRole("button", { name: "open-kb-1" }));

  await waitFor(() => expect(window.location.search).toBe("?kb=kb-1"));
  expect(screen.getByText("document-list:kb-1")).toBeVisible();

  fireEvent.click(
    screen.getByRole("button", { name: /knowledgeBase\.page\.back/ })
  );

  await waitFor(() => expect(window.location.search).toBe(""));
  expect(screen.getByRole("button", { name: "open-kb-1" })).toBeVisible();
});

test("reopens the knowledge base named in the address on load", async () => {
  window.history.replaceState(null, "", "/?kb=kb-2");
  knowledgeBaseService.getKnowledgeBase.mockResolvedValue(second);

  renderKnowledgePage();

  await waitFor(() =>
    expect(screen.getByText("document-list:kb-2")).toBeVisible()
  );
  expect(knowledgeBaseService.getKnowledgeBase).toHaveBeenCalledWith(
    "kb-2",
    null
  );
  expect(knowledgeBaseService.getAllFiles).toHaveBeenCalledWith(
    "kb-2",
    "nexent"
  );
  expect(window.location.search).toBe("?kb=kb-2");
  expect(
    screen.queryByRole("button", { name: "open-kb-1" })
  ).not.toBeInTheDocument();
});

test("returns to the list and clears the address for a knowledge base that is not visible", async () => {
  window.history.replaceState(null, "", "/?kb=missing");
  knowledgeBaseService.getKnowledgeBase.mockResolvedValue(null);

  renderKnowledgePage();

  await waitFor(() =>
    expect(knowledgeBaseService.getKnowledgeBase).toHaveBeenCalledWith(
      "missing",
      null
    )
  );
  await waitFor(() => expect(window.location.search).toBe(""));
  expect(
    await screen.findByRole("button", { name: "open-kb-1" })
  ).toBeVisible();
  expect(screen.queryByText("document-list:missing")).not.toBeInTheDocument();
});

test("keeps the address when the lookup fails so that a reload can retry", async () => {
  window.history.replaceState(null, "", "/?kb=kb-2");
  knowledgeBaseService.getKnowledgeBase.mockRejectedValue(new Error("network"));

  renderKnowledgePage();

  await waitFor(() =>
    expect(knowledgeBaseService.getKnowledgeBase).toHaveBeenCalled()
  );
  await act(async () => {});
  expect(window.location.search).toBe("?kb=kb-2");
  expect(
    await screen.findByRole("button", { name: "open-kb-1" })
  ).toBeVisible();
});

test("drops a pending restore when another knowledge base is opened", async () => {
  window.history.replaceState(null, "", "/?kb=kb-2");
  let resolveLookup!: (knowledgeBase: KnowledgeBase) => void;
  knowledgeBaseService.getKnowledgeBase.mockReturnValue(
    new Promise<KnowledgeBase | null>((resolve) => {
      resolveLookup = resolve;
    })
  );

  renderKnowledgePage();

  fireEvent.click(await screen.findByRole("button", { name: "open-kb-1" }));
  await waitFor(() => expect(window.location.search).toBe("?kb=kb-1"));

  await act(async () => {
    resolveLookup(second);
  });

  expect(screen.getByText("document-list:kb-1")).toBeVisible();
  expect(window.location.search).toBe("?kb=kb-1");
});

test("closes the open knowledge base when the address no longer names one", async () => {
  const { rerenderPage } = renderKnowledgePage();

  fireEvent.click(await screen.findByRole("button", { name: "open-kb-1" }));
  await waitFor(() =>
    expect(screen.getByText("document-list:kb-1")).toBeVisible()
  );
  // The router re-renders once the page has written the address.
  rerenderPage();

  // A sidebar entry to the plain page address keeps the page mounted.
  window.history.replaceState(null, "", "/");
  rerenderPage();

  await waitFor(() =>
    expect(screen.getByRole("button", { name: "open-kb-1" })).toBeVisible()
  );
  expect(screen.queryByText("document-list:kb-1")).not.toBeInTheDocument();
});
