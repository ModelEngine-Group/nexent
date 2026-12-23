// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { App } from "antd";
import { createInstance } from "i18next";
import { I18nextProvider } from "react-i18next";
import { afterEach, expect, it, vi } from "vitest";

import ToolConfigModal from "@/app/agents/components/capability/tool/ToolConfigModal";
import { resourceRequest } from "@/services/resourceVersionService";
import { boundToolText } from "@/lib/boundToolText";
import language from "@/app/i18n";
import zh from "@/public/locales/zh/common.json";
import type { ToolParam } from "@/types/agentConfig";

vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({}),
}));
vi.mock("@/hooks/useConfig", () => ({ useConfig: () => ({}) }));
vi.mock("@/hooks/model/useModelList", () => ({ useModelList: () => ({}) }));

vi.mock("@/services/resourceVersionService", () => ({ resourceRequest: vi.fn() }));
vi.mock("@/app/i18n", () => ({ default: { language: "zh" } }));

afterEach(() => vi.unstubAllGlobals());

it("shows iData document counts and creation dates after opening the configured selector", async () => {
  const i18n = createInstance();
  await i18n.init({
    lng: "zh",
    defaultNS: "common",
    keySeparator: false,
    resources: { zh: { common: zh } },
  });
  const params: ToolParam[] = [
    {
      name: "server_url",
      type: "string",
      required: true,
      value: "http://idata.test",
    },
    {
      name: "api_key",
      type: "string",
      required: true,
      value: "mock-idata-key",
    },
    { name: "user_id", type: "string", required: true, value: "2052" },
    {
      name: "knowledge_space_id",
      type: "string",
      required: true,
      value: "space-beta",
    },
    {
      name: "dataset_ids",
      type: "array",
      required: true,
      value: [],
      description: "知识库",
      description_zh: "知识库",
    },
  ];
  const fetchMock = vi.fn(async (input: string, _init?: RequestInit) => {
    const url = new URL(input);
    if (url.pathname === "/api/idata/knowledge-space") {
      return Response.json([{ id: "space-beta", name: "Beta" }]);
    }
    if (url.pathname === "/api/idata/datasets") {
      const datasets = [
        { id: "populated", name: "民航规章库", count: 12, date: 1746447891951 },
        { id: "empty", name: "test1", count: 0, date: 1746534291951 },
        { id: "legacy", name: "无创建时间的库", count: 1 },
      ];
      return Response.json({
        count: datasets.length,
        indices: datasets.map(({ id }) => id),
        indices_info: datasets.map(({ id, name, count, date }) => ({
          name: id,
          display_name: name,
          stats: { base_info: { doc_count: count, creation_date: date } },
        })),
      });
    }
    throw new Error(`Unexpected request to ${url.pathname}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <I18nextProvider i18n={i18n}>
      <QueryClientProvider client={queryClient}>
        <App>
          <ToolConfigModal
            isOpen
            localOnly
            onCancel={vi.fn()}
            initialParams={params}
            tool={{
              id: "1",
              name: "idata_search",
              description: "iData",
              initParams: params,
            }}
          />
        </App>
      </QueryClientProvider>
    </I18nextProvider>
  );

  const trigger = await screen.findByText("点击选择知识库");
  const config = within(trigger.closest('[role="dialog"]') as HTMLElement);
  fireEvent.click(trigger);
  const drawer = within(
    await screen.findByRole("dialog", { name: "选择 iData 知识库" })
  );
  const list = within(drawer.getByRole("listbox"));
  const option = (name: string) => list.getByRole("option", { name });
  const row = (name: string) => within(option(name));
  expect(row("民航规章库").getByText("12文档")).toBeVisible();
  expect(row("test1").getByText("0文档")).toBeVisible();
  expect(list.queryByText(/向量模型|未知/)).toBeNull();
  expect(option("test1")).toBeDisabled();
  expect(option("民航规章库")).toBeEnabled();
  const dateLabel = (timestamp: number) =>
    `创建于${new Intl.DateTimeFormat("sv-SE").format(timestamp)}`;
  expect(row("民航规章库").getByText(dateLabel(1746447891951))).toBeVisible();
  expect(row("test1").getByText(dateLabel(1746534291951))).toBeVisible();
  expect(row("无创建时间的库").queryByText(/^创建于/)).toBeNull();
  fireEvent.click(option("民航规章库"));
  expect(option("民航规章库")).toHaveAttribute("aria-selected", "true");
  fireEvent.click(drawer.getByRole("button", { name: "确认" }));
  expect((await config.findAllByText("民航规章库", { exact: true })).filter((entry) =>
    entry.closest('[data-config-part="config-column"]')
  )).toHaveLength(1);
  const datasetRequest = fetchMock.mock.calls
    .find(([url]) => new URL(url).pathname === "/api/idata/datasets");
  expect(Object.fromEntries(new URL(datasetRequest![0]).searchParams)).toEqual({
    idata_api_base: "http://idata.test",
    user_id: "2052",
    knowledge_space_id: "space-beta",
  });
  expect(new Headers(datasetRequest![1]?.headers).get("X-Provider-API-Key"))
    .toBe("mock-idata-key");
});

it("updates the actual tool dialog and input tips on binding changes and rollback", async () => {
  const i18n = createInstance();
  await i18n.init({ lng: "zh", defaultNS: "common", keySeparator: false, resources: { zh: { common: zh } } });
  const client = new QueryClient();
  const current = (id: number) => ({
    items: [{
      kind: "tool", resource_id: 37, binding_id: 22, draft_id: id, live_id: 1, revision: String(id),
      versions: [{ id: 2, number: 2 }, { id: 1, number: 1 }],
      tool_text: id === 1
        ? { description: "Old", parameters: { query: "Name" } }
        : { description: "New", parameters: { query: "Code" }, display_zh: { description: "新版查询" } },
    }],
  });
  vi.mocked(resourceRequest).mockImplementation(async (_, selection) =>
    selection ? { before: {}, after: {}, token: "preview" } : current(1)
  );
  render(
    <I18nextProvider i18n={i18n}>
      <QueryClientProvider client={client}>
        <App>
          <ToolConfigModal isOpen showVersions currentAgentId={57} onCancel={vi.fn()} initialParams={[]}
            tool={{
              id: "37", name: "lookup", description: "Old", description_zh: "旧版查询",
              inputs: JSON.stringify({ query: { type: "string", description: "Name", description_zh: "项目名" } }),
              initParams: [],
            }}
          />
        </App>
      </QueryClientProvider>
    </I18nextProvider>
  );
  await waitFor(() => expect(screen.getByText("旧版查询")).toBeVisible());
  const input = await screen.findByPlaceholderText("项目名");
  fireEvent.change(input, { target: { value: "test" } });
  client.setQueryData(["resourceVersions", 57], current(2));
  expect(await screen.findByText("新版查询")).toBeVisible();
  expect(screen.getByPlaceholderText("Code")).toHaveValue("test");
  client.setQueryData(["resourceVersions", 57], current(1));
  await waitFor(() => expect(screen.getByText("旧版查询")).toBeVisible());
  expect(screen.getByPlaceholderText("项目名")).toHaveValue("test");
});

it("localizes each bound field without modifying original instructions", () => {
  const text = {
    description: "查询项目",
    parameters: { query: "Original name", limit: "数量" },
    display_en: { description: "Find a project", "inputs.limit.description": "Count" },
    display_zh: { "inputs.query.description": "项目原名" },
  };
  try {
    language.language = "en";
    expect(boundToolText(text)).toBe("Find a project");
    expect(boundToolText(text, undefined, undefined, "query")).toBe("Original name");
    expect(boundToolText(text, undefined, undefined, "limit")).toBe("Count");
    language.language = "zh-CN";
    expect(boundToolText(text)).toBe("查询项目");
    expect(boundToolText(text, "Old", "已失效", "query")).toBe("项目原名");
    expect(boundToolText(text, undefined, undefined, "limit")).toBe("数量");
    expect(text.parameters.query).toBe("Original name");
  } finally {
    language.language = "zh";
  }
});
