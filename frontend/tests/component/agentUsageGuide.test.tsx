// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
// @vitest-environment-options {"url":"https://web.example.test:30000/team/web/en/agent-space"}

import React from "react";
import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, within } from "@testing-library/dom";
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AgentUsageGuideModal } from "../../app/[locale]/agent-space/components/AgentUsageGuideModal";
import { MyAgentCard } from "../../app/[locale]/agent-space/components/MyAgentCard";
import A2AServerSettingsPanel from "../../app/[locale]/agents/components/a2a/A2AServerSettingsPanel";
import { a2aClientService } from "@/services/a2aService";
import { usePublishedAgentList } from "@/hooks/agent/usePublishedAgentList";
import { fetchPublishedAgentList } from "@/services/agentConfigService";
import { configService } from "@/services/configService";
import agentRepositoryService from "@/services/agentRepositoryService";
import type { MyEditableAgentItem } from "@/types/agentRepository";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { name?: string }) =>
      options?.name ? `${key}:${options.name}` : key,
  }),
}));
vi.mock("@/services/a2aService", () => ({
  a2aClientService: { getServerSettings: vi.fn() },
}));
vi.mock("@/services/configService", () => ({
  configService: { fetchRuntimeFrontendConfig: vi.fn() },
}));
vi.mock("@/services/agentConfigService", () => ({
  fetchPublishedAgentList: vi.fn(),
}));
vi.hoisted(() => {
  const base = document.createElement("base");
  base.setAttribute("data-nexent-base", "");
  base.setAttribute("href", "/team/web/");
  document.head.append(base);
});

const editableAgent: MyEditableAgentItem = {
  agent_id: 41,
  name: "Demo Agent",
  description: "Demo",
  current_version_no: 3,
  version_label: "v3",
  permission: "EDIT",
  repository_info: [],
};
function renderWithProviders(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <App>{node}</App>
    </QueryClientProvider>
  );
}

function renderCard(
  agent: MyEditableAgentItem,
  onUsageGuide = vi.fn(),
  guideMenuProps: Pick<
    React.ComponentProps<typeof MyAgentCard>,
    "guideMenuOpen" | "onGuideMenuOpenChange"
  > = {}
) {
  renderWithProviders(
    <MyAgentCard
      agent={agent}
      onEdit={vi.fn()}
      onView={vi.fn()}
      onViewReview={vi.fn()}
      onDelete={vi.fn()}
      onUsageGuide={onUsageGuide}
      {...guideMenuProps}
    />
  );
  return onUsageGuide;
}

async function openTab(user: ReturnType<typeof userEvent.setup>, key: string) {
  await user.click(await screen.findByRole("tab", { name: key }));
}

beforeEach(() => {
  vi.mocked(configService.fetchRuntimeFrontendConfig).mockResolvedValue({});
  vi.mocked(fetchPublishedAgentList).mockResolvedValue({
    success: true,
    data: [
      {
        id: "41",
        name: "demo_agent",
        display_name: "Demo Agent",
        description: "Demo",
        model: "demo-model",
        max_step: 1,
        provide_run_summary: false,
        tools: [],
      },
    ],
    message: "",
  });
  vi.mocked(a2aClientService.getServerSettings).mockResolvedValue({
    success: true,
    data: { is_enabled: false },
  } as never);
});

describe("Agent usage guide component coverage", () => {
  it("omits migrated listing and evaluation entries without another request", async () => {
    const fetchListings = vi
      .spyOn(agentRepositoryService, "fetchAgentRepositoryListings")
      .mockResolvedValue({ items: [] });
    const onGuideMenuOpenChange = vi.fn();
    renderWithProviders(
      <MyAgentCard
        agent={editableAgent}
        onEdit={vi.fn()}
        onView={vi.fn()}
        onViewReview={vi.fn()}
        onDelete={vi.fn()}
        onUsageGuide={vi.fn()}
        onGuideMenuOpenChange={onGuideMenuOpenChange}
      />
    );

    await userEvent
      .setup()
      .click(
        screen.getByRole("button", { name: "agentRepository.mine.menu.more" })
      );
    await screen.findByRole("menu");
    expect(
      screen.queryByRole("menuitem", {
        name: "agentRepository.mine.menu.apply",
      })
    ).toBeNull();
    expect(
      screen.queryByRole("menuitem", { name: "agentRepository.mine.evaluate" })
    ).toBeNull();
    expect(fetchListings).not.toHaveBeenCalled();
    expect(onGuideMenuOpenChange.mock.calls[0]?.[0]).toBe(true);
    fetchListings.mockRestore();
  });

  it("shows review status from the paged agent data", async () => {
    const fetchListings = vi
      .spyOn(agentRepositoryService, "fetchAgentRepositoryListings")
      .mockResolvedValue({
        items: [
          {
            agent_repository_id: 12,
            agent_id: 41,
            name: "Demo Agent",
            status: "shared",
            version_no: 3,
          },
        ],
      });
    renderCard(
      {
        ...editableAgent,
        repository_info: [
          {
            agent_repository_id: 12,
            status: "shared",
            version_no: 3,
          },
        ],
      },
      vi.fn(),
      {
        onGuideMenuOpenChange: vi.fn(),
      }
    );

    await userEvent
      .setup()
      .click(
        screen.getByRole("button", { name: "agentRepository.mine.menu.more" })
      );
    expect(
      await screen.findByRole("menuitem", {
        name: "agentRepository.mine.menu.review",
      })
    ).toBeInTheDocument();
    expect(
      screen.getByText("repository.status.listed · v3")
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("menuitem", {
        name: "agentRepository.mine.menu.apply",
      })
    ).not.toBeInTheDocument();
    expect(fetchListings).not.toHaveBeenCalled();
    fetchListings.mockRestore();
  });

  it("shows update review when an older version is listed", async () => {
    renderCard({
      ...editableAgent,
      repository_info: [
        { agent_repository_id: 12, status: "pending_review", version_no: 3 },
        { agent_repository_id: 10, status: "shared", version_no: 1 },
      ],
    });

    expect(
      screen.getByText("agentRepository.mine.status.updateReviewing · v3")
    ).toBeInTheDocument();
    await userEvent
      .setup()
      .click(
        screen.getByRole("button", { name: "agentRepository.mine.menu.more" })
      );
    expect(
      screen.getByRole("menuitem", {
        name: "agentRepository.mine.menu.reviewUpdate",
      })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("menuitem", {
        name: "agentRepository.mine.menu.apply",
      })
    ).not.toBeInTheDocument();
  });

  it("UT-FE-AGUG-004 opens the selected published Agent guide from the keyboard-accessible card menu", async () => {
    const user = userEvent.setup();
    const onUsageGuide = renderCard(editableAgent);
    screen
      .getByRole("button", { name: "agentRepository.mine.menu.more" })
      .focus();
    await user.keyboard("{Enter}");
    const usageGuideItem = await screen.findByRole("menuitem", {
      name: "agentRepository.mine.menu.usageGuide",
    });
    await user.click(usageGuideItem);
    expect(onUsageGuide).toHaveBeenCalledOnce();
  });

  it("opens a published target card menu without opening the usage guide modal", async () => {
    const onUsageGuide = renderCard(editableAgent, vi.fn(), {
      guideMenuOpen: true,
      onGuideMenuOpenChange: vi.fn(),
    });

    const usageGuideItem = await screen.findByRole("menuitem", {
      name: "agentRepository.mine.menu.usageGuide",
    });
    expect(usageGuideItem.className).toContain("font-semibold");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await userEvent.setup().click(usageGuideItem);
    expect(onUsageGuide).toHaveBeenCalledOnce();
  });

  it("UT-FE-AGUG-005 hides the usage guide action for a draft", async () => {
    const user = userEvent.setup();
    renderCard({ ...editableAgent, current_version_no: null });
    await user.click(
      screen.getByRole("button", { name: "agentRepository.mine.menu.more" })
    );
    expect(
      screen.queryByText("agentRepository.mine.menu.usageGuide")
    ).not.toBeInTheDocument();
  });

  it("UT-FE-AGUG-006 keeps northbound and A2A visible but performs no share request for read-only users", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AgentUsageGuideModal
        agent={{ ...editableAgent, permission: "READ_ONLY" }}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    expect(
      await screen.findByText(/\/en\/newchat\?agent_id=41/)
    ).toBeInTheDocument();
    await openTab(user, "agentUsageGuide.tabs.northbound");
    expect(
      await screen.findByText("agentUsageGuide.northbound.docs")
    ).toBeInTheDocument();
    await openTab(user, "agentUsageGuide.tabs.a2a");
    expect(
      await screen.findByText("agentUsageGuide.a2a.notEnabled")
    ).toBeInTheDocument();
  });

  it("UT-FE-AGUG-007 defaults to the compact share tab and switches tabs without navigation", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    expect(
      await screen.findByText(/\/en\/newchat\?agent_id=41/)
    ).toBeInTheDocument();
    const shareTab = screen.getByRole("tab", {
      name: "agentUsageGuide.tabs.share",
    });
    expect(shareTab).toHaveAttribute("aria-selected", "true");
    shareTab.focus();
    await user.keyboard("{ArrowRight}");
    await user.keyboard("{Enter}");
    expect(
      screen.getByRole("tab", { name: /agentUsageGuide\.tabs\.northbound/ })
    ).toHaveAttribute("aria-selected", "true");
    await openTab(user, "agentUsageGuide.tabs.a2a");
    expect(window.location.pathname).toBe("/team/web/en/agent-space");
  });

  it("UT-FE-AGUG-008 renders the share link without a share-state request", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    expect(
      await screen.findByText(/\/en\/newchat\?agent_id=41/)
    ).toBeInTheDocument();
    await openTab(user, "agentUsageGuide.tabs.northbound");
    expect(
      screen.getByText("agentUsageGuide.northbound.docs")
    ).toBeInTheDocument();
  });

  it("exposes the in-app Agent conversation deep link from the guide", async () => {
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    expect(
      await screen.findByText(/\/en\/newchat\?agent_id=41/)
    ).toBeInTheDocument();
  });

  it("UT-FE-AGUG-009 copies the deterministic Agent deep link", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn();
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    await user.click(
      await screen.findByRole("button", { name: "common.copy" })
    );
    expect(writeText).toHaveBeenCalledWith(
      `${window.location.origin}/team/web/en/newchat?agent_id=41`
    );
  });

  it("opens the Agent chat link in the current tab", async () => {
    const user = userEvent.setup();
    const locationAssign = vi.fn();
    Object.defineProperty(window, "location", {
      configurable: true,
      value: { ...window.location, assign: locationAssign },
    });
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    await user.click(
      await screen.findByRole("button", { name: "agentUsageGuide.share.open" })
    );
    expect(locationAssign).toHaveBeenCalledWith(
      `${window.location.origin}/team/web/en/newchat?agent_id=41`
    );
  });

  it("UT-FE-AGUG-010 reopening reads the same deterministic link", async () => {
    const { rerender } = renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    expect(
      await screen.findByText(/\/en\/newchat\?agent_id=41/)
    ).toBeInTheDocument();
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <App>
          <AgentUsageGuideModal
            agent={editableAgent}
            locale="en"
            open
            onClose={vi.fn()}
          />
        </App>
      </QueryClientProvider>
    );
    expect(
      await screen.findByText(/\/en\/newchat\?agent_id=41/)
    ).toBeInTheDocument();
    expect(screen.getAllByText(/\/en\/newchat\?agent_id=41/)).toHaveLength(1);
  });

  it("UT-FE-AGUG-013 shows an unavailable state for draft Agents", async () => {
    renderWithProviders(
      <AgentUsageGuideModal
        agent={{ ...editableAgent, current_version_no: null }}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    expect(
      await screen.findByText("agentUsageGuide.share.unavailable")
    ).toBeInTheDocument();
    expect(
      screen.queryByText(/\/en\/newchat\?agent_id=41/)
    ).not.toBeInTheDocument();
  });

  it("UT-FE-AGUG-017 renders and copies a safe northbound curl example", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    await openTab(user, "agentUsageGuide.tabs.northbound");
    const example = await screen.findByText(/\/nb\/v1\/chat\/run/);
    expect(example.textContent).toContain("<YOUR_API_KEY>");
    expect(example.textContent).toContain("demo_agent");
  });

  it("reuses the published list when opening the editor after the northbound guide", async () => {
    function EditorCollaborators() {
      const { availableAgents } = usePublishedAgentList();
      return (
        <ul>
          {availableAgents.map((agent) => <li key={agent.id}>{agent.name}</li>)}
        </ul>
      );
    }

    const user = userEvent.setup();
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const view = render(
      <QueryClientProvider client={client}>
        <App>
          <AgentUsageGuideModal agent={editableAgent} locale="en" open onClose={vi.fn()} />
        </App>
      </QueryClientProvider>
    );
    expect(fetchPublishedAgentList).not.toHaveBeenCalled();
    await openTab(user, "agentUsageGuide.tabs.northbound");
    await screen.findByText(/\bdemo_agent\b/);

    view.rerender(
      <QueryClientProvider client={client}>
        <EditorCollaborators />
      </QueryClientProvider>
    );
    expect(screen.getByRole("listitem")).toHaveTextContent("demo_agent");
  });

  it("keeps guide tab content stable and lets a backdrop click close the modal", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={onClose}
      />
    );

    const content = await screen.findByTestId("agent-usage-guide-content");
    expect(content).toHaveAttribute("data-stable-height", "true");
    expect(content.className).toContain("min-h-[420px]");
    expect(content.className).toContain("overflow-y-auto");

    await user.click(document.querySelector(".ant-modal-wrap")!);
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("adds breathing room between the share notice and its controls", async () => {
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );

    const notice = await screen.findByText("agentUsageGuide.share.notice");
    expect(notice.closest(".ant-alert")?.nextElementSibling).toHaveAttribute(
      "class",
      "pt-2"
    );
  });

  it("renders the northbound curl in a readable code block with an in-panel copy action", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );

    await openTab(user, "agentUsageGuide.tabs.northbound");
    const codePanel = await screen.findByTestId("northbound-curl-example");
    expect(
      within(codePanel)
        .getByText(/\/nb\/v1\/chat\/run/)
        .closest("pre")
    ).not.toBeNull();
    expect(codePanel.className).toContain("bg-slate-950");
    expect(codePanel.className).toContain("text-slate-100");
    expect(
      within(codePanel).getByRole("button", { name: "common.copy" }).className
    ).toContain("absolute");
    expect(
      within(codePanel).getByRole("button", { name: "common.copy" })
    ).toHaveAttribute(
      "style",
      "position: absolute; right: 8px; top: 8px; color: rgb(248, 250, 252); background-color: rgb(30, 41, 59); border-color: rgb(71, 85, 105);"
    );
  });

  it("links to the prefixed API Key page in the current tab without exposing a key", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );

    await openTab(user, "agentUsageGuide.tabs.northbound");
    const apiKeyLink = await screen.findByRole("link", {
      name: "agentUsageGuide.northbound.stepKey",
    });
    expect(apiKeyLink).toHaveAttribute("href", "/team/web/en/users");
    expect(apiKeyLink).not.toHaveAttribute("target");
    expect(document.body.textContent).not.toContain("sk-real-secret");
  });

  it("UT-FE-AGUG-018 uses the browser origin, port and deployment prefix for the northbound example", async () => {
    const user = userEvent.setup();
    vi.mocked(configService.fetchRuntimeFrontendConfig).mockRejectedValue(new Error("unavailable"));
    renderWithProviders(
      <AgentUsageGuideModal agent={editableAgent} locale="en" open onClose={vi.fn()} />
    );

    await openTab(user, "agentUsageGuide.tabs.northbound");

    const example = await screen.findByTestId("northbound-curl-example");
    expect(example).toHaveTextContent("https://web.example.test:30000/team/web/api/nb/v1/chat/run");
    expect(configService.fetchRuntimeFrontendConfig).not.toHaveBeenCalled();
  });

  it("UT-FE-AGUG-019 copies the displayed same-origin curl command", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AgentUsageGuideModal agent={editableAgent} locale="en" open onClose={vi.fn()} />
    );

    await openTab(user, "agentUsageGuide.tabs.northbound");
    const example = await screen.findByTestId("northbound-curl-example");
    const command = example.querySelector("code")!.textContent;
    expect(command).toContain("https://web.example.test:30000/team/web/api/nb/v1/chat/run");
    await user.click(within(example).getByRole("button", { name: "common.copy" }));
    expect(await navigator.clipboard.readText()).toBe(command);
  });

  it("adds breathing room between the API key notice and documentation link", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    await openTab(user, "agentUsageGuide.tabs.northbound");
    const docsLink = await screen.findByRole("link", {
      name: /agentUsageGuide\.northbound\.docs/,
    });
    expect(docsLink.parentElement).toHaveAttribute("class", "pt-2");
  });

  it("UT-FE-AGUG-020 states credential isolation and never renders a real API key", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    await openTab(user, "agentUsageGuide.tabs.northbound");
    expect(
      await screen.findByText("agentUsageGuide.northbound.keyNotice")
    ).toBeInTheDocument();
    expect(document.body.textContent).toContain("<YOUR_API_KEY>");
    expect(document.body.textContent).not.toContain("sk-real-secret");
  });

  it("UT-FE-AGUG-021 lazily loads enabled A2A settings and exposes the authoritative endpoint", async () => {
    const user = userEvent.setup();
    vi.mocked(a2aClientService.getServerSettings).mockResolvedValue({
      success: true,
      data: {
        is_enabled: true,
        endpoint_id: "agent-card-41",
        supported_interfaces: [
          { protocolBinding: "HTTP+JSON", url: "http://internal.example:5013/agent" },
          { protocolBinding: "JSONRPC", url: "http://internal.example:5013/rpc" },
        ],
      },
    } as never);
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    expect(a2aClientService.getServerSettings).not.toHaveBeenCalled();
    await openTab(user, "agentUsageGuide.tabs.a2a");
    const endpoint = "https://web.example.test:30000/team/web/api/nb/a2a/agent-card-41";
    const card = await screen.findByText(endpoint + "/.well-known/agent-card.json");
    for (const suffix of ["/message:send", "/message:stream", "/tasks/{task_id}", "/v1"]) {
      expect(screen.getByText(endpoint + suffix)).toBeVisible();
    }
    await user.click(screen.getByRole("button", { name: "common.copy a2a.server.agentCardUrl" }));
    expect(await navigator.clipboard.readText()).toBe(card.textContent);
    expect(document.body.textContent).not.toContain("internal.example");
    expect(a2aClientService.getServerSettings).toHaveBeenCalledOnce();
  });

  it("UT-FE-AGUG-022 shows publishing guidance without inventing an A2A address", async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AgentUsageGuideModal
        agent={editableAgent}
        locale="en"
        open
        onClose={vi.fn()}
      />
    );
    await openTab(user, "agentUsageGuide.tabs.a2a");
    expect(
      await screen.findByText("agentUsageGuide.a2a.notEnabled")
    ).toBeInTheDocument();
    expect(
      screen.queryByText(/\/api\/nb\/a2a\//)
    ).not.toBeInTheDocument();
  });

  it.each([
    ["HTTPRest", "/message:send", "/v1"],
    ["JSON-RPC", "/v1", "/message:send"],
  ])("only displays endpoints for the advertised %s binding", (protocolBinding, shown, absent) => {
    renderWithProviders(
      <A2AServerSettingsPanel endpointId="demo" supportedInterfaces={[{ protocolBinding }]} />
    );

    const endpoint = "https://web.example.test:30000/team/web/api/nb/a2a/demo";
    expect(screen.getByText(endpoint + "/.well-known/agent-card.json")).toBeVisible();
    expect(screen.getByText(endpoint + shown)).toBeVisible();
    expect(screen.queryByText(endpoint + absent)).not.toBeInTheDocument();
  });
});
