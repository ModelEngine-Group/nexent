// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import AgentEditor from "@/app/agents/[agentId]/page";
import { useAgentStore } from "@/stores/agentStore";
import {
  clearAgentNewMark,
  fetchAgentList,
  searchAgentInfo,
} from "@/services/agentConfigService";

const editor = vi.hoisted(() => ({
  router: { replace: vi.fn() },
  initialize: vi.fn(),
  resetFlow: vi.fn(),
}));
vi.mock("next/navigation", () => ({
  useParams: () => ({
    locale: "en",
    agentId: location.pathname.split("/").pop(),
  }),
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => editor.router,
}));
vi.mock("react-i18next", async (original) => ({
  ...(await original<typeof import("react-i18next")>()),
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { exists: () => false },
  }),
}));
vi.mock("@/services/agentConfigService", async (original) => ({
  ...(await original<typeof import("@/services/agentConfigService")>()),
  searchAgentInfo: vi.fn(),
}));
vi.mock("@/stores/agentStore", () => {
  const state = {
    currentAgentId: null as number | null,
    waitForIdle: async () => true,
    initialize: editor.initialize,
  };
  return {
    useAgentStore: Object.assign(
      (select: (value: typeof state) => unknown) => select(state),
      { getState: () => state },
    ),
  };
});
vi.mock("@/hooks/agent/useAgentInfo", () => ({
  useAgentInfo: () => ({ agentInfo: null, refetch: vi.fn() }),
}));
vi.mock("@/hooks/agent/useAgentVersionDetail", () => ({
  useAgentVersionDetail: () => ({ agentVersionDetail: null }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: null }),
}));
vi.mock("@/contexts/nl2AgentFlow", () => ({
  Nl2AgentFlowProvider: ({ children }: React.PropsWithChildren) => children,
  useNl2AgentFlow: () => ({
    resetFlow: editor.resetFlow,
    sessionGeneration: 0,
  }),
}));
vi.mock("@/app/agents/agent-version", () => ({ default: () => null }));
vi.mock("@/app/agents/[agentId]/components/debug/agent-debug", () => ({
  default: () => null,
}));
vi.mock("@/app/agents/[agentId]/components/agent-editor-split", () => ({
  AgentEditorSplit: ({ children }: React.PropsWithChildren) => children,
}));
vi.mock("@/app/newchat/assistant-ui/nl2agent-chat-panel", () => ({
  Nl2AgentChatPanel: () => null,
}));
vi.mock("@/app/agents/[agentId]/agent-config", async () => {
  const { useAgentStore } = await import("@/stores/agentStore");
  return {
    default: () => (
      <div data-testid="config">{useAgentStore.getState().currentAgentId}</div>
    ),
  };
});

describe("UT-FE-015 editor route", () => {
  const initialPath = location.href;
  afterEach(() => {
    cleanup();
    history.replaceState(null, "", initialPath);
    useAgentStore.getState().currentAgentId = null;
    vi.mocked(searchAgentInfo).mockReset();
  });

  function open(id: string) {
    history.replaceState(null, "", "/en/agents/" + id);
    const client = new QueryClient();
    const page = () => (
      <QueryClientProvider client={client}>
        <App>
          <AgentEditor />
        </App>
      </QueryClientProvider>
    );
    const view = render(page());
    return { ...view, navigate: () => view.rerender(page()) };
  }

  it("keeps the latest route and panel when the first draft resolves last", async () => {
    editor.initialize.mockImplementation(({ id }) => {
      useAgentStore.getState().currentAgentId = Number(id);
    });
    const first =
      Promise.withResolvers<Awaited<ReturnType<typeof searchAgentInfo>>>();
    const draft = (id: string) =>
      ({ success: true, data: { id } }) as Awaited<
        ReturnType<typeof searchAgentInfo>
      >;
    vi.mocked(searchAgentInfo)
      .mockReturnValueOnce(first.promise)
      .mockResolvedValueOnce(draft("18"));
    const view = open("17");
    await waitFor(() =>
      expect(searchAgentInfo).toHaveBeenCalledWith(17, undefined, 0),
    );
    expect(screen.getByRole("status")).toHaveTextContent("common.loading");
    expect(screen.queryByTestId("config")).toBeNull();
    history.replaceState(null, "", "/en/agents/18");
    view.navigate();
    expect(await screen.findByTestId("config")).toHaveTextContent("18");
    expect(searchAgentInfo).toHaveBeenLastCalledWith(18, undefined, 0);
    await act(async () => {
      first.resolve(draft("17"));
      await first.promise;
    });
    expect(editor.initialize).toHaveBeenCalledTimes(1);
    expect(location.pathname).toBe("/en/agents/18");
    expect(editor.router.replace).not.toHaveBeenCalled();
    expect(screen.getByTestId("config")).toHaveTextContent("18");
    expect(screen.getByTestId("config")).toBeVisible();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("redirects invalid routes without loading a draft", () => {
    for (const id of ["0", "-1", "2.5"]) {
      const view = open(id);
      expect(editor.router.replace).toHaveBeenCalledWith("/en/agents");
      expect(screen.queryByTestId("config")).toBeNull();
      editor.router.replace.mockClear();
      view.unmount();
    }
    expect(searchAgentInfo).not.toHaveBeenCalled();
  });

  it("explains a deleted draft and returns to the agent list", async () => {
    vi.mocked(searchAgentInfo).mockResolvedValueOnce({
      success: false,
      status: 404,
      data: null,
      message: "gone",
    });
    open("17");
    expect(
      await screen.findByText("agentConfig.agents.agentDeleted"),
    ).toBeVisible();
    expect(editor.router.replace).toHaveBeenCalledWith("/en/agents");
    expect(editor.initialize).not.toHaveBeenCalled();
    expect(screen.queryByTestId("config")).toBeNull();
  });
});

vi.mock("@/lib/auth", () => ({ getAuthHeaders: () => ({}) }));

describe("UT-FE-015 Agent NEW status", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("maps the NEW flag on real agents and clears only the selected agent", async () => {
    const request = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json([
          { agent_id: 17, name: "new", is_new: true },
          { agent_id: 18, name: "existing" },
        ]),
      )
      .mockResolvedValueOnce(Response.json({}));
    vi.stubGlobal("fetch", request);
    const list = await fetchAgentList();
    expect(list.success).toBe(true);
    expect(list.data).toMatchObject([
      { id: "17", is_new: true },
      { id: "18", is_new: false },
    ]);
    expect(request).toHaveBeenCalledTimes(1);
    expect((await clearAgentNewMark(list.data[0].id)).success).toBe(true);
    expect(request).toHaveBeenLastCalledWith(
      expect.stringMatching(/\/agent\/clear_new\/17$/),
      expect.objectContaining({ method: "PUT" }),
    );
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("does not report a rejected NEW mark update as successful", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(null, { status: 403 })),
    );
    expect(await clearAgentNewMark(17)).toMatchObject({
      success: false,
      data: null,
    });
  });
});
