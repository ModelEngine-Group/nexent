// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { createMemoryRouter, Link, RouterProvider } from "react-router";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { expect, test, vi } from "vitest";

import { MemoryManager } from "@/app/memory/MemoryManager";
import { fetchWithErrorHandling } from "@/services/api";
import type { MemoryRecord } from "@/services/memoryRecordService";
import {
  saveLongTermDraft,
  type LongTermMemoryDraft,
} from "@/services/memoryService";

vi.mock("react-i18next", () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t, i18n: { resolvedLanguage: "en" } }) };
});
vi.mock("@/components/permission/Can", () => ({ Can: () => null }));
vi.mock("@/hooks/memory/useTenantMemorySettings", () => ({
  useTenantMemorySettings: () => ({ data: { enabled: true } }),
}));
vi.mock("@/app/memory/DreamingConfigCards", () => ({
  DreamingConfigCards: () => null,
}));
vi.mock("@/components/common/markdownRenderer", () => ({
  MarkdownRenderer: () => null,
}));
vi.mock("@/app/memory/ProviderConfigCard", () => ({
  ProviderConfigCard: () => null,
}));
vi.mock("@/services/memoryService", () => ({
  loadMemoryConfig: vi.fn().mockResolvedValue({
    memoryEnabled: true,
    shareOption: "always",
    disableAgentIds: [],
    disableUserAgentIds: [],
    externalProviderTopK: 20,
  }),
  fetchLongTermActive: vi
    .fn()
    .mockResolvedValue({ empty: true, version: null }),
  fetchLongTermVersions: vi.fn().mockResolvedValue({ count: 0, items: [] }),
  fetchLongTermDraft: vi.fn().mockResolvedValue(null),
  saveLongTermDraft: vi.fn(),
  setExternalProviderTopK: vi.fn(),
  setMemorySwitch: vi.fn(),
  subscribeMemorySwitch: () => () => undefined,
}));
vi.mock("@/services/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/api")>()),
  fetchWithErrorHandling: vi.fn(),
}));

function renderMemoryManager() {
  const router = createMemoryRouter(
    [
      {
        path: "/memory",
        element: (
          <App>
            <Link to="/other">Leave memory</Link>
            <MemoryManager />
          </App>
        ),
      },
      { path: "/other", element: <div>Other page</div> },
    ],
    { initialEntries: ["/memory"] }
  );
  return render(<RouterProvider router={router} />);
}

test("loading the Agent memory list displays saved statuses without writing records", async () => {
  const records: MemoryRecord[] = [
    {
      memory_id: 1,
      layer: "agent",
      memory_type: "short_term",
      status: "active",
      content: "Active memory with incompatible embedding",
      agent_id: null,
      agent_name: null,
      conversation_id: null,
      conversation_title: null,
      create_time: null,
      embedding_compatible: false,
    },
    {
      memory_id: 2,
      layer: "agent",
      memory_type: "short_term",
      status: "disabled",
      content: "Disabled memory with compatible embedding",
      agent_id: null,
      agent_name: null,
      conversation_id: null,
      conversation_title: null,
      create_time: null,
      embedding_compatible: true,
    },
  ];
  const request = vi.mocked(fetchWithErrorHandling);
  request.mockImplementation(async (_url, options) =>
    Response.json(options?.method === "GET" ? { items: records } : {})
  );

  renderMemoryManager();

  const agentTab = await screen.findByRole("tab", {
    name: /memory\.longTerm\.scope\.agent/,
  });
  await waitFor(() => expect(agentTab).toHaveTextContent("2"));
  expect(request.mock.calls.map(([, options]) => options?.method)).toEqual([
    "GET",
  ]);

  fireEvent.click(agentTab);
  for (const record of records) {
    const row = await screen.findByRole("row", {
      name: new RegExp(record.content),
    });
    expect(
      within(row).getByText(`memory.status.${record.status}`)
    ).toBeVisible();
  }
});

test("a failed Agent memory list load reports an error without writing records", async () => {
  const request = vi.mocked(fetchWithErrorHandling);
  request.mockRejectedValue(new Error("Memory list unavailable"));

  renderMemoryManager();

  expect(
    await screen.findByText("memory.manager.loadListFailed")
  ).toBeVisible();
  expect(request.mock.calls.map(([, options]) => options?.method)).toEqual([
    "GET",
  ]);
});

async function openUserDraftEditor() {
  fireEvent.click(
    await screen.findByRole("tab", { name: "memory.longTerm.scope.user" })
  );
  const title = await screen.findByRole("heading", {
    name: "memory.longTerm.user.title",
  });
  const panel = title.closest<HTMLElement>(".long-term-memory-panel")!;
  await within(panel).findByText("memory.longTerm.empty");
  fireEvent.click(
    within(panel).getByRole("button", { name: "memory.longTerm.edit" })
  );
  return within(panel).getByRole("textbox", {
    name: "memory.longTerm.editorLabel",
  });
}

test("navigation waits for the latest draft revision, including edits made during an in-flight save", async () => {
  vi.mocked(fetchWithErrorHandling).mockResolvedValue(
    Response.json({ items: [] })
  );
  let finishFirstSave!: (draft: LongTermMemoryDraft) => void;
  const save = vi.mocked(saveLongTermDraft).mockReset();
  save.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finishFirstSave = resolve;
      })
  );
  save.mockResolvedValueOnce({
    content: "latest edit",
    revision: "r2",
    parent_version_id: null,
  });

  renderMemoryManager();
  // Both scope panels stay mounted after visiting their tabs.
  fireEvent.click(
    await screen.findByRole("tab", { name: "memory.longTerm.scope.tenant" })
  );
  const editor = await openUserDraftEditor();
  fireEvent.change(editor, { target: { value: "first edit" } });
  fireEvent.click(screen.getByRole("link", { name: "Leave memory" }));
  expect(screen.queryByText("Other page")).not.toBeInTheDocument();

  await waitFor(() =>
    expect(save).toHaveBeenCalledWith("user", "first edit", null, null)
  );
  fireEvent.change(editor, { target: { value: "latest edit" } });
  finishFirstSave({
    content: "first edit",
    revision: "r1",
    parent_version_id: null,
  });
  expect(await screen.findByText("Other page")).toBeVisible();
  expect(save).toHaveBeenNthCalledWith(2, "user", "latest edit", "r1", null);
});

test("failed draft save keeps the editor open when leaving the page", async () => {
  vi.mocked(fetchWithErrorHandling).mockResolvedValue(
    Response.json({ items: [] })
  );
  const save = vi
    .mocked(saveLongTermDraft)
    .mockReset()
    .mockRejectedValueOnce(new Error("save failed"));

  renderMemoryManager();
  const editor = await openUserDraftEditor();
  fireEvent.change(editor, { target: { value: "unsaved edit" } });
  fireEvent.click(screen.getByRole("link", { name: "Leave memory" }));
  await waitFor(
    () => expect(save).toHaveBeenCalledWith("user", "unsaved edit", null, null),
    {
      timeout: 5000,
    }
  );
  expect(
    await screen.findByRole(
      "button",
      { name: "memory.longTerm.retry" },
      { timeout: 5000 }
    )
  ).toBeVisible();
  expect(editor).toHaveValue("unsaved edit");
  expect(screen.queryByText("Other page")).not.toBeInTheDocument();
});
