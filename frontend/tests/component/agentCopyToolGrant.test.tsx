// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { App } from "antd";
import { afterEach, describe, expect, it, vi } from "vitest";
import AgentConfigActions from "@/app/agents/components/agent-config-actions";
import translations from "@/public/locales/zh/common.json";

const { replace, reset } = vi.hoisted(() => ({
  replace: vi.fn(),
  reset: vi.fn(),
}));

vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ canAccessRoute: () => true }),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  usePathname: () => "/zh/agents/266",
  useParams: () => ({ agentId: "266", locale: "zh" }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: keyof typeof translations, options?: Record<string, unknown>) => {
      const label = translations[key];
      if (typeof label !== "string") return key;
      return label.replace(/\{\{(\w+)\}\}/g, (_, name: string) =>
        options?.[name] === undefined ? "" : String(options[name])
      );
    },
  }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ canAccessRoute: () => true }),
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
vi.mock("@/stores/agentStore", () => ({
  useAgentStore: (selector: (state: { reset: typeof reset }) => unknown) =>
    selector({ reset }),
}));

const GRANTED = { tool_id: 1, name: "charts_query", params: [], source: "mcp" };
const UNGRANTED = {
  tool_id: 2,
  name: "secret_query",
  params: [],
  source: "mcp",
};

type Responder = (init?: RequestInit) => unknown | Response;

/** Answer the requests of the copy flow by the end of their URL. */
function serve(responders: Record<string, Responder>) {
  const request = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const match = Object.entries(responders).find(([suffix]) =>
      url.endsWith(suffix)
    );
    if (!match) return Promise.reject(new Error(`Unexpected request: ${url}`));
    const answer = match[1](init);
    return Promise.resolve(
      answer instanceof Response ? answer : Response.json(answer)
    );
  });
  vi.stubGlobal("fetch", request);
  return request;
}

function requestsTo(request: ReturnType<typeof serve>, suffix: string) {
  return request.mock.calls.filter(([input]) => String(input).endsWith(suffix));
}

function bodies(request: ReturnType<typeof serve>, suffix: string) {
  return requestsTo(request, suffix).map(([, init]) =>
    JSON.parse(String(init?.body))
  );
}

function copyAgent(
  toolList: Responder,
  responses: { agentUpdate?: Responder; toolUpdate?: Responder } = {}
) {
  const request = serve({
    "/agent/search_info": () => ({
      agent_id: 266,
      name: "源智能体",
      display_name: "源智能体",
      permission: "EDIT",
      tools: [GRANTED, UNGRANTED],
    }),
    "/tool/list?schema_version=2": toolList,
    "/agent/check_name": () => [
      { name_conflict: false, display_name_conflict: false },
    ],
    "/agent/update": responses.agentUpdate ?? (() => ({ agent_id: 300 })),
    "/tool/update": responses.toolUpdate ?? (() => ({ updated: true })),
  });
  // A failed request must not be retried: the default of three retries would
  // delay the refusal of the tool list by several seconds.
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <App>
        <AgentConfigActions
          agentId={266}
          agentName="源智能体"
          readOnly={false}
          variant="table"
        />
      </App>
    </QueryClientProvider>
  );
  fireEvent.click(
    screen.getByRole("button", {
      name: translations["agentRepository.mine.menu.more"],
    })
  );
  fireEvent.click(
    screen.getByRole("menuitem", {
      name: translations["agent.contextMenu.copy"],
    })
  );
  return request;
}

afterEach(() => vi.unstubAllGlobals());

describe("copying an Agent that uses an MCP service", () => {
  it("leaves out a tool of a service the user holds no grant for and names it", async () => {
    const request = copyAgent(
      // Only the tool list knows which services the user may use.
      () => [GRANTED, { ...UNGRANTED, mcp_grant_missing: true }]
    );

    expect(
      await screen.findByText("已忽略1个不可用工具：secret_query")
    ).toBeInTheDocument();
    expect(await screen.findByText("智能体复制成功")).toBeInTheDocument();

    expect(bodies(request, "/agent/update")[0].enabled_tool_ids).toEqual([1]);
    expect(bodies(request, "/tool/update")).toEqual([
      expect.objectContaining({ tool_id: 1, agent_id: 300, enabled: true }),
    ]);
  });

  it("keeps a tool whose service is granted", async () => {
    const request = copyAgent(() => [
      GRANTED,
      { ...UNGRANTED, mcp_grant_missing: false },
    ]);

    expect(await screen.findByText("智能体复制成功")).toBeInTheDocument();
    expect(screen.queryByText(/已忽略\d+个不可用工具/)).not.toBeInTheDocument();

    expect(bodies(request, "/agent/update")[0].enabled_tool_ids).toEqual([
      1, 2,
    ]);
    expect(bodies(request, "/tool/update").map((body) => body.tool_id)).toEqual(
      [1, 2]
    );
  });

  it("sends every tool when the tool list cannot be read and reports the server's refusal", async () => {
    const request = copyAgent(() => new Response("failed", { status: 500 }), {
      // The server refuses the save before anything is written, because the
      // copy flow could not leave the tool out itself.
      agentUpdate: () =>
        new Response(
          JSON.stringify({ detail: { code: "resource_not_visible" } }),
          { status: 400 }
        ),
    });

    // The translation mock of this file resolves flat keys only, so the
    // component renders the key it asked for.
    expect(
      await screen.findByText("resourceGrant.bindingRefused")
    ).toBeInTheDocument();
    expect(screen.queryByText("智能体复制成功")).not.toBeInTheDocument();
    expect(screen.queryByText("Request failed: 400")).not.toBeInTheDocument();

    // Nothing is left out, and no tool of the refused copy is configured.
    expect(bodies(request, "/agent/update")[0].enabled_tool_ids).toEqual([
      1, 2,
    ]);
    expect(requestsTo(request, "/tool/update")).toHaveLength(0);
  });

  it("names the reason when the server refuses the save for another tool than expected", async () => {
    // The tool list is read, every service is granted, and the server still
    // refuses: the grant was revoked between the read and the save.
    copyAgent(() => [GRANTED, UNGRANTED], {
      agentUpdate: () =>
        new Response(
          JSON.stringify({ detail: { code: "resource_not_visible" } }),
          { status: 400 }
        ),
    });

    expect(
      await screen.findByText("resourceGrant.bindingRefused")
    ).toBeInTheDocument();
    expect(screen.queryByText("智能体复制成功")).not.toBeInTheDocument();
  });
});
