// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { createInstance } from "i18next";
import { I18nextProvider } from "react-i18next";
import { afterEach, expect, it, vi } from "vitest";

import SkillConfigModal from "@/components/skill-config/SkillConfigModal";
import zh from "@/public/locales/zh/common.json";
import type { SkillParam } from "@/types/agentConfig";

vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({}),
}));
vi.mock("@/hooks/useConfig", () => ({ useConfig: () => ({}) }));
vi.mock("@/hooks/model/useModelList", () => ({ useModelList: () => ({}) }));

afterEach(() => vi.unstubAllGlobals());

it("loads and saves a Dify dataset using the connection entered in the Skill form", async () => {
  const i18n = createInstance();
  await i18n.init({ lng: "zh", defaultNS: "common", keySeparator: false,
    resources: { zh: { common: zh } } });
  const initialParams: SkillParam[] = [
    { name: "server_url", type: "string", required: true },
    { name: "api_key", type: "string", sensitive: true, required: true },
    { name: "dataset_ids", type: "array", required: true, description_zh: "Dify 知识库" },
  ];
  const fetchDatasets = vi.fn(async (_input: string, _init?: RequestInit) =>
    Response.json({ indices: ["sample"], count: 1, indices_info: [{
      name: "sample", display_name: "验收知识库", stats: { base_info: { doc_count: 1 } },
    }] })
  );
  vi.stubGlobal("fetch", fetchDatasets);
  const onSave = vi.fn();
  render(
    <I18nextProvider i18n={i18n}>
      <QueryClientProvider client={new QueryClient()}>
        <SkillConfigModal isOpen onCancel={vi.fn()} onSave={onSave}
          currentAgentId={386}
          initialParams={initialParams}
          skill={{ skill_id: 122, name: "search-dify", source: "official", description: "" }} />
      </QueryClientProvider>
    </I18nextProvider>
  );

  fireEvent.change(await screen.findByPlaceholderText("server_url"), { target: { value: "http://dify.test/v1" } });
  fireEvent.change(screen.getByPlaceholderText("api_key"), { target: { value: "fixture-key" } });
  fireEvent.click(screen.getByText(/点击选择.*Dify 知识库/));
  const selector = within(await screen.findByRole("dialog", { name: "选择 Dify 知识库" }));
  fireEvent.click(await selector.findByRole("option", { name: "验收知识库" }));
  fireEvent.click(selector.getByRole("button", { name: "确认" }));
  fireEvent.click(screen.getByRole("button", { name: "保存" }));

  const [input, init] = fetchDatasets.mock.calls[0];
  const request = new URL(input);
  expect(request.pathname).toBe("/api/dify/datasets");
  expect(Object.fromEntries(request.searchParams)).toEqual({ dify_api_base: "http://dify.test/v1" });
  expect(new Headers(init?.headers).get("X-Provider-API-Key")).toBe("fixture-key");
  expect(onSave).toHaveBeenCalledWith(expect.arrayContaining([
    expect.objectContaining({ name: "dataset_ids", value: ["sample"] }),
  ]));
});
