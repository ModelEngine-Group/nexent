// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App, ConfigProvider } from "antd";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Document, KnowledgeBase } from "@/types/knowledgeBase";
import DataConfigWrapper from "@/app/knowledges/KnowledgeBaseConfiguration";
import { useDocumentContext } from "@/app/knowledges/contexts/DocumentContext";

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
  updateSummaryFrequency: vi.fn(),
}));

const routerSnapshot = vi.hoisted(() => ({ search: null as string | null }));
vi.mock("next/navigation", () => ({
  useSearchParams: () =>
    new URLSearchParams(routerSnapshot.search ?? window.location.search),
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
  default: function MockDocumentList({
    knowledgeBaseId,
    documents,
    onRefresh,
    onDeleteKnowledgeBase,
    onSummaryFrequencyChange,
  }: {
    knowledgeBaseId: string;
    documents: Document[];
    onRefresh: () => void;
    onDeleteKnowledgeBase: () => void;
    onSummaryFrequencyChange: (frequency: string) => void;
  }) {
    const { state } = useDocumentContext();
    const loading =
      state.isLoadingDocuments || state.loadingKbIds.has(knowledgeBaseId);
    return (
      <>
        <button onClick={onDeleteKnowledgeBase}>Delete base</button>
        <div>document-list:{knowledgeBaseId}</div>
        <div role="status">
          {loading
            ? "loading"
            : documents
                .map((file) => [file.name, file.status].join(" "))
                .join(",")}
        </div>
        {state.loadErrorsByKbId?.[knowledgeBaseId] && (
          <div role="alert">Load failed</div>
        )}
        <button onClick={onRefresh} disabled={loading}>
          Refresh documents
        </button>
        <button onClick={() => onSummaryFrequencyChange("disabled")}>
          Change summary frequency
        </button>
      </>
    );
  },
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
  const client = new QueryClient();
  const view = render(buildPage(), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
  return { ...view, rerenderPage: () => view.rerender(buildPage()) };
}

beforeEach(() => {
  knowledgeBaseService.previewBoundAgents.mockResolvedValue({ agents: [] });
  routerSnapshot.search = null;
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

test("reopens the knowledge base named in the address and resumes pending files", async () => {
  window.history.replaceState(null, "", "/?kb=kb-2");
  knowledgeBaseService.getKnowledgeBase.mockResolvedValue(second);
  const file = { id: "file-2", name: "report.pdf" };
  knowledgeBaseService.getAllFiles
    .mockResolvedValueOnce([{ ...file, status: "WAIT_FOR_PROCESSING" }])
    .mockResolvedValue([{ ...file, status: "COMPLETED" }]);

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
    "nexent",
    expect.any(AbortSignal)
  );
  expect(
    await screen.findByText("report.pdf WAIT_FOR_PROCESSING")
  ).toBeVisible();
  expect(
    await screen.findByText("report.pdf COMPLETED", {}, { timeout: 6000 })
  ).toBeVisible();
  expect(knowledgeBaseService.getAllFiles).toHaveBeenCalledTimes(2);
  expect(window.location.search).toBe("?kb=kb-2");
  expect(
    screen.queryByRole("button", { name: "open-kb-1" })
  ).not.toBeInTheDocument();
});

test("loads documents after clicking a catalog card without a polling event", async () => {
  knowledgeBaseService.getAllFiles.mockResolvedValueOnce([
    { id: "file-1", name: "first.pdf" },
  ]);
  renderKnowledgePage();

  fireEvent.click(await screen.findByRole("button", { name: "open-kb-1" }));

  await waitFor(() =>
    expect(screen.getByRole("status")).toHaveTextContent("first.pdf")
  );
  expect(
    screen.getByRole("button", { name: "Refresh documents" })
  ).toBeEnabled();
});

test("allows retry after loading documents for a catalog card fails", async () => {
  knowledgeBaseService.getAllFiles
    .mockRejectedValueOnce(new Error("File list timed out"))
    .mockResolvedValueOnce([{ id: "file-1", name: "first.pdf" }]);
  renderKnowledgePage();

  fireEvent.click(await screen.findByRole("button", { name: "open-kb-1" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Load failed");
  fireEvent.click(screen.getByRole("button", { name: "Refresh documents" }));

  await waitFor(() =>
    expect(screen.getByRole("status")).toHaveTextContent("first.pdf")
  );
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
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

test("opens the first card even when the SPA router still reports the previous knowledge base", async () => {
  window.history.replaceState({ idx: 2 }, "", "/?kb=kb-2");
  routerSnapshot.search = "?kb=kb-2";
  knowledgeBaseService.getKnowledgeBase.mockResolvedValue(second);
  renderKnowledgePage();
  await screen.findByText("document-list:kb-2");

  fireEvent.click(
    screen.getByRole("button", { name: /knowledgeBase\.page\.back/ })
  );
  fireEvent.click(await screen.findByRole("button", { name: "open-kb-1" }));

  await waitFor(() => expect(window.location.search).toBe("?kb=kb-1"));
  expect(screen.getByText("document-list:kb-1")).toBeVisible();
  expect(screen.queryByText("document-list:kb-2")).not.toBeInTheDocument();
  expect(window.history.state).toEqual({ idx: 2 });
});

test("a save from the previous knowledge base cannot reopen it after switching cards", async () => {
  let completeSave!: () => void;
  knowledgeBaseService.updateSummaryFrequency.mockReturnValueOnce(
    new Promise<void>((resolve) => {
      completeSave = resolve;
    })
  );
  renderKnowledgePage();
  fireEvent.click(await screen.findByRole("button", { name: "open-kb-2" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Change summary frequency" })
  );
  fireEvent.click(
    screen.getByRole("button", { name: /knowledgeBase\.page\.back/ })
  );
  fireEvent.click(await screen.findByRole("button", { name: "open-kb-1" }));

  await act(async () => completeSave());

  expect(screen.getByText("document-list:kb-1")).toBeVisible();
  expect(window.location.search).toBe("?kb=kb-1");
});

async function confirmDelete() {
  fireEvent.click(await screen.findByRole("button", { name: "Delete base" }));
  fireEvent.click(await screen.findByText("knowledgeBase.modal.deleteConfirm.confirm"));
  await waitFor(() => expect(knowledgeBaseService.deleteKnowledgeBase).toHaveBeenCalledOnce());
}

test.each([{ status: "success" }, { status: "pending", knowledge_id: 1 }])(
  "leaves the target detail on $status and preserves other URL parameters",
  async (receipt) => {
    window.history.replaceState(null, "", "/?tab=local&kb=kb-1#top");
    knowledgeBaseService.getKnowledgeBase.mockResolvedValue(first);
    knowledgeBaseService.deleteKnowledgeBase.mockResolvedValue(receipt);
    renderKnowledgePage();
    await confirmDelete();
    await waitFor(() => expect(window.location.search).toBe("?tab=local"));
    expect(window.location.hash).toBe("#top");
    expect(screen.queryByText("document-list:kb-1")).not.toBeInTheDocument();
    expect(await screen.findByText(receipt.status === "pending"
      ? "knowledgeBase.message.deletePending" : "knowledgeBase.message.deleteSuccess")).toBeVisible();
  }
);

test("retains the active detail when deletion is rejected", async () => {
  knowledgeBaseService.deleteKnowledgeBase.mockRejectedValue(new Error("Blocked"));
  renderKnowledgePage();
  fireEvent.click(await screen.findByRole("button", { name: "open-kb-1" }));
  await confirmDelete();
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(screen.getByText("document-list:kb-1")).toBeVisible();
  expect(window.location.search).toBe("?kb=kb-1");
});

test.each([403, 404, "060101", "060104", "000202"])(
  "clears an inaccessible detail on %s without requesting files", async (code) => {
    window.history.replaceState(null, "", "/?kb=old");
    knowledgeBaseService.getKnowledgeBase.mockRejectedValue({ code });
    renderKnowledgePage();
    await waitFor(() => expect(window.location.search).toBe(""));
    expect(knowledgeBaseService.getAllFiles).not.toHaveBeenCalled();
  }
);

test("a late deletion cancels the old request and keeps polling the new detail", async () => {
  let accept!: () => void;
  knowledgeBaseService.deleteKnowledgeBase.mockReturnValueOnce(
    new Promise((resolve) => { accept = () => resolve({ status: "pending", knowledge_id: 1 }); })
  );
  const file = { id: "file-2", name: "next.pdf" };
  knowledgeBaseService.getAllFiles
    .mockReturnValueOnce(new Promise(() => {}))
    .mockResolvedValueOnce([{ ...file, status: "PROCESSING" }])
    .mockResolvedValue([{ ...file, status: "COMPLETED" }]);
  const { rerenderPage } = renderKnowledgePage();
  fireEvent.click(await screen.findByRole("button", { name: "open-kb-1" }));
  const signal = knowledgeBaseService.getAllFiles.mock.calls[0][2];
  await confirmDelete();

  knowledgeBaseService.getKnowledgeBase.mockResolvedValue(second);
  window.history.replaceState(null, "", "/?kb=kb-2");
  rerenderPage();
  expect(await screen.findByText("next.pdf PROCESSING")).toBeVisible();
  await act(async () => accept());
  expect(signal.aborted).toBe(true);
  expect(
    await screen.findByText("next.pdf COMPLETED", {}, { timeout: 6000 })
  ).toBeVisible();
  expect(screen.getByText("document-list:kb-2")).toBeVisible();
  expect(window.location.search).toBe("?kb=kb-2");
});
