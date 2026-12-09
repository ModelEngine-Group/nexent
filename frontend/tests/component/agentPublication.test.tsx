// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { usePublishedAgentList } from "@/hooks/agent/usePublishedAgentList";
import { AgentPublication } from "../../app/[locale]/agents/[agentId]/components/agent-publication";

vi.mock("@/base-path.mjs", () => ({ BASE_PATH: "/team/web" }));

const mocks = vi.hoisted(() => ({
  settings: vi.fn(),
  config: vi.fn(),
  published: vi.fn(),
  copy: vi.fn(),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("next/navigation", () => ({
  useParams: () => ({ locale: "zh" }),
}));
vi.mock("@/services/a2aService", () => ({
  a2aClientService: { getServerSettings: mocks.settings },
}));
vi.mock("@/services/configService", () => ({
  configService: { fetchRuntimeFrontendConfig: mocks.config },
}));
vi.mock("@/services/agentConfigService", () => ({
  fetchPublishedAgentList: mocks.published,
}));

function PublishedAgentConsumer() {
  const { availableAgents } = usePublishedAgentList();
  return (
    <span data-testid="published-agent-count">{availableAgents.length}</span>
  );
}

function setup() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <App>
        <PublishedAgentConsumer />
        <AgentPublication agentId={42} agentName="draft_name" />
      </App>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  mocks.copy.mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: mocks.copy },
  });
  mocks.config.mockResolvedValue({
    northboundBaseUrl: "https://old-gateway.example.test",
  });
  mocks.published.mockResolvedValue({
    success: true,
    data: [{ id: "42", name: "published_name" }],
  });
  mocks.settings.mockResolvedValue({
    success: true,
    data: {
      is_enabled: true,
      endpoint_id: "a2a_example",
      supported_interfaces: [
        {
          protocolBinding: "HTTP+JSON",
          url: "http://internal-gateway:5013/api/nb/a2a/a2a_example",
          protocolVersion: "1.0",
        },
        {
          protocolBinding: "JSONRPC",
          url: "http://internal-gateway:5013/api/nb/a2a/a2a_example/v1",
          protocolVersion: "1.0",
        },
      ],
    },
  });
});

describe("published agent access information", () => {
  it("displays and copies the API example using only the current Web entry", async () => {
    setup();
    await waitFor(() =>
      expect(screen.getByText(/published_name/)).toBeInTheDocument()
    );
    const example = screen.getByText(/published_name/).textContent;
    expect(example).toContain(
      `${window.location.origin}/team/web/api/nb/v1/chat/run`
    );
    expect(example).toContain("Authorization: Bearer <YOUR_API_KEY>");
    expect(example).not.toContain("Cookie");
    fireEvent.click(
      screen.getByRole("button", {
        name: "common.copy agent.publication.example",
      })
    );
    await waitFor(() => expect(mocks.copy).toHaveBeenCalledWith(example));
    expect(mocks.config).not.toHaveBeenCalled();
  });

  it("uses the same public Web entry for every advertised A2A protocol", async () => {
    setup();
    await waitFor(() =>
      expect(screen.getByText(/published_name/)).toBeInTheDocument()
    );
    const base = `${window.location.origin}/team/web/api/nb/a2a/a2a_example`;
    const card = `${base}/.well-known/agent-card.json`;
    expect(screen.getByLabelText("a2a.server.agentCardUrl")).toHaveValue(card);
    fireEvent.click(
      screen.getByRole("button", {
        name: "common.copy a2a.server.agentCardUrl",
      })
    );
    await waitFor(() => expect(mocks.copy).toHaveBeenCalledWith(card));
    for (const suffix of [
      "/message:send",
      "/message:stream",
      "/tasks/{task_id}",
      "/v1",
    ]) {
      expect(screen.getByText(base + suffix)).toBeInTheDocument();
    }
    expect(mocks.settings).toHaveBeenCalledWith(42);
    expect(screen.getByTestId("published-agent-count")).toHaveTextContent("1");
  });

  it("only lists endpoints for protocols supported by the published agent", async () => {
    mocks.settings.mockResolvedValue({
      success: true,
      data: {
        is_enabled: true,
        endpoint_id: "rpc_only",
        supported_interfaces: [
          { protocolBinding: "JSONRPC", protocolVersion: "1.0" },
        ],
      },
    });
    setup();
    const base = `${window.location.origin}/team/web/api/nb/a2a/rpc_only`;
    expect(await screen.findByText(base + "/v1")).toBeInTheDocument();
    expect(screen.queryByText(base + "/message:send")).not.toBeInTheDocument();
  });

  it("copies the selected agent link and opens preview and API key settings in the current tab", async () => {
    setup();
    fireEvent.click(
      screen.getByRole("button", { name: "agent.publication.share" })
    );
    await waitFor(() =>
      expect(mocks.copy).toHaveBeenCalledWith(
        `${window.location.origin}/team/web/zh/newchat?agent_id=42`
      )
    );
    const preview = screen.getByRole("button", {
      name: "agent.publication.preview",
    });
    const locationDescriptor = Object.getOwnPropertyDescriptor(
      window,
      "location"
    )!;
    const assign = vi.fn();
    Object.defineProperty(window, "location", {
      configurable: true,
      value: { ...window.location, assign },
    });
    try {
      fireEvent.click(preview);
      expect(assign).toHaveBeenCalledWith(
        `${window.location.origin}/team/web/zh/newchat?agent_id=42`
      );
    } finally {
      Object.defineProperty(window, "location", locationDescriptor);
    }
    expect(screen.getByRole("link", { name: /API Key/ })).not.toHaveAttribute(
      "target"
    );
    expect(screen.getByRole("link", { name: /API Key/ })).toHaveAttribute(
      "href",
      "/team/web/zh/users"
    );
  });

  it("shows disabled A2A guidance without inventing endpoints", async () => {
    mocks.settings.mockResolvedValue({
      success: true,
      data: { is_enabled: false },
    });
    setup();
    expect(
      await screen.findByText("agentUsageGuide.a2a.notEnabled")
    ).toBeInTheDocument();
    expect(
      screen.queryByLabelText("a2a.server.agentCardUrl")
    ).not.toBeInTheDocument();
  });

  it("shows not-enabled guidance when unregistered A2A settings return 404", async () => {
    mocks.settings.mockResolvedValue({ success: false, statusCode: 404 });
    setup();
    expect(
      await screen.findByText("agentUsageGuide.a2a.notEnabled")
    ).toBeInTheDocument();
    expect(
      screen.queryByText("agent.publication.loadFailed")
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "common.retry" })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByLabelText("a2a.server.agentCardUrl")
    ).not.toBeInTheDocument();
    expect(
      screen.queryByLabelText("a2a.server.endpointId")
    ).not.toBeInTheDocument();
  });

  it("shows a retry action for a server-declared A2A failure", async () => {
    mocks.settings.mockResolvedValue({
      success: false,
      message: "unavailable",
    });
    setup();
    const retry = await screen.findByRole("button", { name: "common.retry" });
    mocks.settings.mockResolvedValue({
      success: true,
      data: { is_enabled: false },
    });
    fireEvent.click(retry);
    expect(
      await screen.findByText("agentUsageGuide.a2a.notEnabled")
    ).toBeInTheDocument();
  });
});
