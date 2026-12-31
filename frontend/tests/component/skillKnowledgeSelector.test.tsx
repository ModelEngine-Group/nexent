// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { createInstance } from "i18next";
import { I18nextProvider } from "react-i18next";
import { afterEach, expect, it, vi } from "vitest";

import SkillConfigModal from "@/components/skill-config/SkillConfigModal";
import { modelService } from "@/services/modelService";
import { toolParamError } from "@/components/tool-config/ToolParamControl";
import zh from "@/public/locales/zh/common.json";
import type { SkillParam } from "@/types/agentConfig";

vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({}),
}));
vi.mock("@/hooks/useConfig", () => ({
  useConfig: () => ({
    data: {
      app: { datamateUrl: "https://dm.invalid" },
      models: { rerank: { modelName: "rank", displayName: "Ranker" } },
    },
  }),
}));
vi.mock("@/hooks/model/useModelList", () => ({ useModelList: () => ({}) }));

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("loads and saves a Dify dataset using the connection entered in the Skill form", async () => {
  const i18n = createInstance();
  await i18n.init({
    lng: "zh",
    defaultNS: "common",
    keySeparator: false,
    resources: { zh: { common: zh } },
  });
  const initialParams: SkillParam[] = [
    { name: "server_url", type: "string", required: true },
    { name: "api_key", type: "string", sensitive: true, required: true },
    {
      name: "dataset_ids",
      type: "array",
      required: true,
      description_zh: "Dify 知识库",
    },
  ];
  const fetchDatasets = vi.fn<
    (input: string, init?: RequestInit) => Promise<Response>
  >(async () =>
    Response.json({
      indices: ["sample"],
      count: 1,
      indices_info: [
        {
          name: "sample",
          display_name: "验收知识库",
          stats: { base_info: { doc_count: 1 } },
        },
      ],
    })
  );
  vi.stubGlobal("fetch", fetchDatasets);
  const onSave = vi.fn();
  render(
    <I18nextProvider i18n={i18n}>
      <QueryClientProvider client={new QueryClient()}>
        <SkillConfigModal
          isOpen
          onCancel={vi.fn()}
          onSave={onSave}
          currentAgentId={386}
          initialParams={initialParams}
          skill={{
            skill_id: 122,
            name: "search-dify",
            source: "official",
            description: "",
          }}
        />
      </QueryClientProvider>
    </I18nextProvider>
  );

  fireEvent.change(await screen.findByPlaceholderText("server_url"), {
    target: { value: "http://dify.test/v1" },
  });
  fireEvent.change(screen.getByPlaceholderText("api_key"), {
    target: { value: "fixture-key" },
  });
  fireEvent.click(screen.getByText(/点击选择.*Dify 知识库/));
  const selector = within(
    await screen.findByRole("dialog", { name: "选择 Dify 知识库" })
  );
  fireEvent.click(await selector.findByRole("option", { name: "验收知识库" }));
  fireEvent.click(selector.getByRole("button", { name: "确认" }));
  fireEvent.click(screen.getByRole("button", { name: "保存" }));

  const [input, init] = fetchDatasets.mock.calls[0];
  const request = new URL(input);
  expect(request.pathname).toBe("/api/dify/datasets");
  expect(Object.fromEntries(request.searchParams)).toEqual({
    dify_api_base: "http://dify.test/v1",
  });
  expect(new Headers(init?.headers).get("X-Provider-API-Key")).toBe(
    "fixture-key"
  );
  expect(onSave).toHaveBeenCalledWith(
    expect.arrayContaining([
      expect.objectContaining({ name: "index_names", value: ["sample"] }),
    ])
  );
});

async function openFields(
  toolName: string,
  params: SkillParam[],
  shared = true
) {
  const i18n = createInstance();
  await i18n.init({
    lng: "zh",
    defaultNS: "common",
    keySeparator: false,
    resources: { zh: { common: zh } },
  });
  const onSave = vi.fn();
  render(
    <I18nextProvider i18n={i18n}>
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <SkillConfigModal
          isOpen
          onCancel={vi.fn()}
          onSave={onSave}
          currentAgentId={386}
          initialParams={params}
          skill={{
            skill_id: 122,
            name: "fixture",
            source: "official",
            description: "",
            ...(shared
              ? { config_source: "tool" as const, tool_name: toolName }
              : {}),
          }}
        />
      </QueryClientProvider>
    </I18nextProvider>
  );
  return onSave;
}

it.each([
  ["analyze_image", "Vision", 8],
  ["analyze_text_file", "Language", 7],
] as const)(
  "resolves %s model labels and sends an explicit clear",
  async (toolName, label, id) => {
    vi.spyOn(modelService, "getAllModels").mockResolvedValue([
      { type: "vlm", id: 8, displayName: "Vision" },
      { type: "llm", id: 7, displayName: "Language" },
    ] as Awaited<ReturnType<typeof modelService.getAllModels>>);
    const save = await openFields(toolName, [
      { name: "selected_model_id", type: "number", required: false, value: id },
    ]);
    expect(await screen.findByText(label)).toBeInTheDocument();
    fireEvent.click(document.querySelector(".ant-select-clear")!);
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(save).toHaveBeenCalledWith([
      expect.objectContaining({ changed: true, value: null }),
    ]);
  }
);

it("keeps similarly named custom Skill fields independent", async () => {
  await openFields(
    "analyze_image",
    [{ name: "selected_model_id", type: "number", required: false, value: 8 }],
    false
  );
  expect(await screen.findByRole("spinbutton")).toHaveValue("8");
  expect(screen.queryByRole("combobox")).toBeNull();
});

it("keeps missing IDs on partial catalog reads and excludes hidden rerank settings", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) =>
      String(input).includes("health")
        ? Response.json({ status: "healthy", elasticsearch: "connected" })
        : Response.json({
            indices: ["one"],
            indices_info: [{ name: "one", display_name: "Visible KB" }],
          })
    )
  );
  const save = await openFields("knowledge_base_search", [
    {
      name: "index_names",
      type: "array",
      required: true,
      value: ["one", "two"],
    },
    { name: "search_mode", type: "string", required: true, value: "accurate" },
    { name: "rerank", type: "boolean", required: false, value: true },
    {
      name: "rerank_model_name",
      type: "string",
      required: false,
      value: "rank",
    },
  ]);
  expect(await screen.findByText("Visible KB")).toBeInTheDocument();
  expect(screen.getByText("two")).toBeInTheDocument();
  expect(screen.getByText("精确检索")).toBeInTheDocument();
  expect(screen.getByText("Ranker")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("switch"));
  expect(screen.queryByText("Ranker")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "保存" }));
  expect(save.mock.calls[0][0]).toEqual([
    expect.objectContaining({
      name: "index_names",
      changed: false,
      value: ["one", "two"],
    }),
    expect.objectContaining({ name: "search_mode", changed: false }),
    expect.objectContaining({ name: "rerank", changed: true, value: false }),
  ]);
});

it("reads DataMate names without syncing or submitting the displayed default URL", async () => {
  const requests = vi.fn(async (input: string) =>
    String(input).includes("health")
      ? Response.json({ status: "healthy", elasticsearch: "connected" })
      : Response.json({
          indices: ["dm"],
          indices_info: [{ name: "dm", display_name: "DM docs" }],
        })
  );
  vi.stubGlobal("fetch", requests);
  const save = await openFields("datamate_search", [
    { name: "server_url", type: "string", required: false },
    { name: "index_names", type: "array", required: true, value: ["dm"] },
  ]);
  expect(await screen.findByText("DM docs")).toBeInTheDocument();
  expect(screen.getByDisplayValue("https://dm.invalid")).toBeInTheDocument();
  expect(
    requests.mock.calls.map(
      ([url]) => new URL(url, window.location.origin).pathname
    )
  ).toEqual(["/api/indices/health", "/api/indices"]);
  fireEvent.click(screen.getByRole("button", { name: "保存" }));
  expect(save.mock.calls[0][0][0].changed).toBe(false);
});

it.each(["tavily", "exa", "linkup"])(
  "keeps %s credentials masked and rejects out-of-range counts",
  async (provider) => {
    const save = await openFields(provider + "_search", [
      {
        name: provider + "_api_key",
        type: "string",
        sensitive: true,
        required: true,
        configured: true,
      },
      {
        name: "max_results",
        type: "number",
        required: false,
        value: 4,
        constraints: { ge: 1, le: 100 },
      },
      { name: "image_filter", type: "boolean", required: false, value: false },
    ]);
    const count = await screen.findByRole("spinbutton");
    expect(document.querySelector('input[type="password"]')).toHaveValue("");
    fireEvent.change(count, { target: { value: "101" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(save).not.toHaveBeenCalled();
    fireEvent.change(count, { target: { value: "100" } });
    fireEvent.click(screen.getByRole("switch"));
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(save.mock.calls[0][0]).toEqual([
      expect.objectContaining({ changed: false }),
      expect.objectContaining({ changed: true, value: 100 }),
      expect.objectContaining({ changed: true, value: true }),
    ]);
  }
);

it("validates SSH paths, port ranges and provider URLs with the same rules", () => {
  const t = (key: string) => key;
  const field = { type: "string", required: false } as const;
  expect(toolParamError({ ...field, name: "init_path" }, "  ", t)).toMatch(
    /initPathEmpty/
  );
  expect(
    toolParamError({ ...field, name: "server_url" }, "ftp://other", t)
  ).toMatch(/invalidUrlProtocol/);
  expect(
    toolParamError({ ...field, name: "server_url" }, "invalid", t)
  ).toMatch(/invalidUrlFormat/);
  const port = {
    ...field,
    name: "ssh_port",
    type: "number",
    constraints: { gt: 0, lt: 65536 },
  } as const;
  expect(toolParamError(port, 0, t)).toMatch(/number.gt/);
  expect(toolParamError(port, 65536, t)).toMatch(/number.lt/);
  expect(toolParamError(port, 22, t)).toBeUndefined();
});
