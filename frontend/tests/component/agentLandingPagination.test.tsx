// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { AgentDiscoveryRequest } from "@/types/agentConfig";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AgentLandingPage } from "@/app/newchat/assistant-ui/agent-landing";

const state = vi.hoisted(() => ({
  agents: Array.from({ length: 13 }, (_, index) => ({
    id: String(index + 1),
    agent_id: index + 1,
    name: `Agent ${String(index + 1).padStart(2, "0")}`,
    description: "Published agent",
  })),
  fetchPage: vi.fn(),
}));

vi.mock("@/services/agentConfigService", () => ({
  fetchAgentDiscoveryPage: (...args: unknown[]) => state.fetchPage(...args),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { id: "user", tenantId: "tenant" } }),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: "en" },
  }),
}));

const cards = () => screen.queryAllByRole("button", { name: /^Agent \d+/ });

const renderLanding = (onSelectAgent = vi.fn()) =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <AgentLandingPage onSelectAgent={onSelectAgent} />
    </QueryClientProvider>
  );

describe("Agent discovery pagination", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    state.fetchPage
      .mockReset()
      .mockImplementation(
        async ({ tab, page, pageSize }: AgentDiscoveryRequest) => {
          const agents = tab === "favorites" ? [] : state.agents;
          return {
            items: agents.slice((page - 1) * pageSize, page * pageSize),
            total: agents.length,
          };
        }
      );
  });

  it("requests only the first page of 12 and offers the configuration page sizes", async () => {
    renderLanding();
    await waitFor(() => expect(cards()).toHaveLength(12));
    expect(state.fetchPage).toHaveBeenCalledTimes(1);
    expect(state.fetchPage).toHaveBeenCalledWith(
      { tab: "all", page: 1, pageSize: 12, search: "", agentIds: undefined },
      expect.any(AbortSignal)
    );
    expect(screen.queryByText("Agent 13")).not.toBeInTheDocument();
    fireEvent.mouseDown(screen.getByRole("combobox"));
    await waitFor(() =>
      expect(
        screen.getAllByRole("option").map((item) => item.textContent)
      ).toEqual(["10 / page", "12 / page", "20 / page", "50 / page"])
    );
  });

  it("requests a partial last page and resets to page one when the size changes", async () => {
    const onSelectAgent = vi.fn();
    renderLanding(onSelectAgent);
    await screen.findByText("Agent 01");
    fireEvent.click(
      screen.getByText("2", { selector: ".ant-pagination-item a" })
    );
    expect(state.fetchPage.mock.lastCall?.[0]).toMatchObject({
      page: 2,
      pageSize: 12,
    });
    await screen.findByText("Agent 13");
    expect(cards()).toHaveLength(1);
    expect(state.fetchPage).toHaveBeenLastCalledWith(
      expect.objectContaining({ page: 2, pageSize: 12 }),
      expect.any(AbortSignal)
    );
    fireEvent.mouseDown(screen.getByRole("combobox"));
    fireEvent.click(await screen.findByText("10 / page"));
    await waitFor(() => expect(cards()).toHaveLength(10));
    expect(state.fetchPage).toHaveBeenLastCalledWith(
      expect.objectContaining({ page: 1, pageSize: 10 }),
      expect.any(AbortSignal)
    );
    expect(onSelectAgent).not.toHaveBeenCalled();
  });

  it("requests page one with the new search from page two", async () => {
    renderLanding();
    await screen.findByText("Agent 01");
    fireEvent.click(
      screen.getByText("2", { selector: ".ant-pagination-item a" })
    );
    await screen.findByText("Agent 13");
    fireEvent.change(
      screen.getByPlaceholderText("chat.agentLanding.searchPlaceholderName"),
      { target: { value: "Agent" } }
    );
    await screen.findByText("Agent 01");
    expect(state.fetchPage).toHaveBeenLastCalledWith(
      expect.objectContaining({ page: 1, search: "Agent" }),
      expect.any(AbortSignal)
    );
  });

  it("loads recent only on selection and forwards the session order", async () => {
    sessionStorage.setItem("nexent_recent_agent_ids", "[13,2]");
    renderLanding();
    await screen.findByText("Agent 01");
    fireEvent.click(
      screen.getByRole("tab", { name: "chat.agentLanding.tabRecent" })
    );
    await waitFor(() =>
      expect(state.fetchPage).toHaveBeenLastCalledWith(
        expect.objectContaining({ tab: "recent", page: 1, agentIds: [13, 2] }),
        expect.any(AbortSignal)
      )
    );
    fireEvent.click(
      screen.getByRole("tab", { name: "chat.agentLanding.tabFavorites" })
    );
    expect(
      await screen.findByText("chat.agentLanding.emptyFavorites")
    ).toBeInTheDocument();
  });

  it("shows loading and allows retry after a page request fails", async () => {
    state.fetchPage.mockRejectedValueOnce(new Error("failed"));
    renderLanding();
    expect(screen.getByRole("status")).toHaveTextContent(
      "chat.chat.loadingAgents"
    );
    const retry = await screen.findByRole("button", {
      name: "chat.threadList.retry",
    });
    fireEvent.click(retry);
    await screen.findByText("Agent 01");
  });
});
