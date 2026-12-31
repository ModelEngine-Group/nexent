// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { afterEach, describe, expect, it, vi } from "vitest";
import AgentConfigActions from "@/app/agents/components/agent-config-actions";
import translations from "@/public/locales/zh/common.json";

const { replace, reset } = vi.hoisted(() => ({
  replace: vi.fn(),
  reset: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  usePathname: () => "/zh/agents/266",
  useParams: () => ({ agentId: "266", locale: "zh" }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: keyof typeof translations, options?: { references?: string }) => {
      const label = translations[key];
      return (typeof label === "string" ? label : key).replace(
        "{{references}}",
        () => options?.references ?? ""
      );
    },
  }),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({
    confirm: ({ onOk }: { onOk: () => void }) => onOk(),
  }),
}));
vi.mock("@/hooks/agent/useAgentInfo", () => ({
  useAgentInfo: () => ({ agentInfo: null }),
}));
vi.mock("@/hooks/agentRepository/useAgentRepositoryListings", () => ({
  useCreateAgentRepositoryListing: () => ({ isPending: false }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ canAccessRoute: () => false }),
}));
vi.mock("@/stores/agentStore", () => ({
  useAgentStore: (selector: (state: { reset: typeof reset }) => unknown) =>
    selector({ reset }),
}));
vi.mock("@/lib/auth", () => ({
  getAuthHeaders: () => ({ "Content-Type": "application/json" }),
}));

function renderActions(variant: "menu" | "table" = "table") {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App>
        <AgentConfigActions
          agentId={266}
          agentName="我的智能体031"
          readOnly={false}
          variant={variant}
        />
      </App>
    </QueryClientProvider>
  );
}

function confirmDeletion(response: Response) {
  const request = vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", request);
  renderActions();
  fireEvent.click(
    screen.getByRole("button", {
      name: translations["agent.contextMenu.delete"],
    })
  );
  return request;
}

afterEach(() => vi.unstubAllGlobals());

describe("agent deletion feedback", () => {
  it("shows the referencing draft and published version after a 409 and stays on the page", async () => {
    const request = confirmDeletion(
      Response.json(
        {
          detail: {
            code: "agent_version_in_use",
            details: {
              references: [
                {
                  agent_id: 272,
                  version_no: 0,
                  display_name: "搜索智能体哈哈",
                },
                {
                  agent_id: 272,
                  version_no: 4,
                  display_name: "搜索智能体哈哈",
                },
              ],
            },
          },
        },
        { status: 409 }
      )
    );

    expect(
      await screen.findByText(/搜索智能体哈哈 \(草稿\).*搜索智能体哈哈 \(v4\)/)
    ).toBeInTheDocument();
    expect(request).toHaveBeenCalledWith(
      expect.stringMatching(/\/api\/agent$/),
      expect.objectContaining({
        method: "DELETE",
        body: JSON.stringify({ agent_id: 266 }),
      })
    );
    expect(screen.queryByText("智能体删除成功")).not.toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
    expect(reset).not.toHaveBeenCalled();
  });

  it("explains the conflict when no reference names are visible", async () => {
    confirmDeletion(
      Response.json(
        {
          detail: { code: "agent_version_in_use", details: { references: [] } },
        },
        { status: 409 }
      )
    );
    expect(
      await screen.findByText(translations["agent.collaborative.delete.inUse"])
    ).toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });

  it("shows a localized failure for an unexpected error", async () => {
    confirmDeletion(
      Response.json({ detail: "Agent delete error." }, { status: 500 })
    );
    expect(await screen.findByText("智能体删除失败")).toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });

  it("shows success and leaves the detail page after a successful delete", async () => {
    confirmDeletion(Response.json({}));
    expect(await screen.findByText("智能体删除成功")).toBeInTheDocument();
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/zh/agents"));
    expect(reset).toHaveBeenCalledOnce();
  });
});

describe("agent copy configuration", () => {
  async function copyAgent({
    variant = "table",
    guide,
    tool,
    toolResponse = Response.json({}),
  }: {
    variant?: "menu" | "table";
    guide?: { greeting_message: string; example_questions: string[] };
    tool?: {
      name: string;
      source: string;
      params: { name: string; default: unknown }[];
    };
    toolResponse?: Response;
  }) {
    const saveAgent = vi.fn<(body: unknown) => void>();
    const saveTool = vi.fn<(body: unknown) => void>();
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      if (url.endsWith("/api/agent/search_info")) {
        return Response.json({
          agent_id: 266,
          name: "source",
          display_name: "源智能体",
          permission: "EDIT",
          ...guide,
          tools: tool ? [{ ...tool, tool_id: 19 }] : [],
        });
      }
      if (url.endsWith("/api/tool/list?schema_version=2"))
        return Response.json([]);
      if (url.endsWith("/api/agent/check_name")) return Response.json([{}]);
      if (url.endsWith("/api/agent/update")) {
        saveAgent(JSON.parse(String(init.body)));
        return Response.json({ agent_id: 267 });
      }
      if (url.endsWith("/api/tool/update")) {
        saveTool(JSON.parse(String(init.body)));
        return toolResponse;
      }
      throw new Error(`Unexpected request: ${url}`);
    });
    renderActions(variant);
    fireEvent.click(
      screen.getByRole("button", {
        name: translations["agentRepository.mine.menu.more"],
      })
    );
    fireEvent.click(
      await screen.findByRole("menuitem", {
        name: translations["agent.contextMenu.copy"],
      })
    );
    return { saveAgent, saveTool };
  }

  it.each([
    ["menu", "Welcome!", ["First?", "Second?"]],
    ["table", "Welcome!", ["First?", "Second?"]],
    ["menu", "", ["Only question?"]],
    ["table", "Greeting only", []],
    ["menu", "", []],
  ] as const)(
    "preserves the conversation guide from the %s view (%#)",
    async (variant, greeting, questions) => {
      const guide = {
        greeting_message: greeting,
        example_questions: [...questions],
      };
      const { saveAgent } = await copyAgent({ variant, guide });

      expect(await screen.findByText("智能体复制成功")).toBeInTheDocument();
      expect(saveAgent).toHaveBeenCalledExactlyOnceWith(
        expect.objectContaining(guide)
      );
    }
  );

  it.each([
    [
      "ragflow_search",
      "local",
      "dataset_ids",
      '["kb1"]',
      { index_names: ["kb1"] },
    ],
    ["aidp_search", "local", "kds_list", ["kb2"], { index_names: ["kb2"] }],
    [
      "haotian_search",
      "local",
      "dataset_ids",
      "kb1, kb2",
      { index_names: ["kb1", "kb2"] },
    ],
    ["dify_search", "local", "dataset_ids", null, {}],
    [
      "ragflow_search",
      "mcp",
      "dataset_ids",
      '["external"]',
      { dataset_ids: '["external"]' },
    ],
  ] as const)(
    "copies %s (%s) with the expected scope",
    async (name, source, field, value, scope) => {
      const { saveTool } = await copyAgent({
        tool: {
          name,
          source,
          params: [
            { name: field, default: value },
            { name: "top_k", default: 5 },
          ],
        },
      });

      expect(await screen.findByText("智能体复制成功")).toBeInTheDocument();
      expect(saveTool).toHaveBeenCalledExactlyOnceWith({
        tool_id: 19,
        agent_id: 267,
        enabled: true,
        params: { ...scope, top_k: 5 },
      });
    }
  );

  it("reports failure when the copy's tool configuration is rejected", async () => {
    const { saveTool } = await copyAgent({
      tool: {
        name: "ragflow_search",
        source: "local",
        params: [{ name: "dataset_ids", default: '["kb1"]' }],
      },
      toolResponse: Response.json(
        { detail: "The selected knowledge base is unavailable." },
        { status: 422 }
      ),
    });

    expect(await screen.findByText("智能体复制失败")).toBeInTheDocument();
    expect(saveTool).toHaveBeenCalledOnce();
    expect(screen.queryByText("智能体复制成功")).not.toBeInTheDocument();
  });
});
