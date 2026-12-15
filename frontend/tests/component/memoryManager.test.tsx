// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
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

vi.mock("react-i18next", () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t }) };
});
vi.mock("@/components/permission/Can", () => ({ Can: () => null }));
vi.mock("@/hooks/memory/useTenantMemorySettings", () => ({
  useTenantMemorySettings: () => ({ data: { enabled: true } }),
}));
vi.mock("@/app/memory/DreamingConfigCards", () => ({
  DreamingConfigCards: () => null,
}));
vi.mock("@/app/memory/LongTermMemoryPanel", () => ({
  LongTermMemoryPanel: () => null,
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
  setExternalProviderTopK: vi.fn(),
  setMemorySwitch: vi.fn(),
  subscribeMemorySwitch: () => () => undefined,
}));
vi.mock("@/services/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/api")>()),
  fetchWithErrorHandling: vi.fn(),
}));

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

  render(
    <App>
      <MemoryManager />
    </App>
  );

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

  render(
    <App>
      <MemoryManager />
    </App>
  );

  expect(
    await screen.findByText("memory.manager.loadListFailed")
  ).toBeVisible();
  expect(request.mock.calls.map(([, options]) => options?.method)).toEqual([
    "GET",
  ]);
});
