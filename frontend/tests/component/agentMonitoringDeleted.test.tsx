// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AgentMonitoringDetails } from "@/app/ops/dashboard/AgentMonitoringDetails";
import { getAgentMonitoringList } from "@/services/agentMonitoringService";
import type { AgentMonitoringRow } from "@/types/agentMonitoring";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "zh" } }),
}));
vi.mock("@/services/agentMonitoringService", () => ({
  getAgentMonitoringList: vi.fn(),
}));

const listApi = vi.mocked(getAgentMonitoringList);

const selection = {
  tenantId: "tenant",
  startDate: "2026-11-17",
  endDate: "2026-11-23",
  agentId: null,
  groupIds: [],
};

function row(overrides: Partial<AgentMonitoringRow>): AgentMonitoringRow {
  return {
    tenant_id: "tenant",
    agent_id: 8,
    name: "gone",
    display_name: "Gone Agent",
    is_current: false,
    metrics: null,
    tokens: { total_tokens: null },
    token_status: { coverage_state: "uncovered", data_as_of: null, is_stale: false },
    ...overrides,
  } as AgentMonitoringRow;
}

function wrapper({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      {children}
    </QueryClientProvider>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("agent monitoring deleted-agent display", () => {
  it("keeps a deleted agent's name and appends the deleted suffix", async () => {
    listApi.mockResolvedValue({
      data: {
        items: [row({ agent_deleted: true })],
        total: 1,
        current_agent_count: 0,
      },
      coverage_state: "covered",
      data_as_of: null,
      is_stale: false,
      token_status: { coverage_state: "covered", data_as_of: null, is_stale: false },
    } as never);

    render(
      <AgentMonitoringDetails
        queryKey={["agentMonitoring", "user", "tenant", selection] as never}
        scopeLoading={false}
        hasRange
        selectedResource=""
        inventory={[]}
        canViewStatistics={() => false}
        onViewStatistics={vi.fn()}
      />,
      { wrapper }
    );

    const cell = await screen.findByText(/Gone Agent/);
    expect(cell).toHaveTextContent("common.deletedAgentSuffix");
  });

  it("does not append the suffix for a current agent", async () => {
    listApi.mockResolvedValue({
      data: {
        items: [row({ agent_id: 9, display_name: "Live Agent", is_current: true })],
        total: 1,
        current_agent_count: 1,
      },
      coverage_state: "covered",
      data_as_of: null,
      is_stale: false,
      token_status: { coverage_state: "covered", data_as_of: null, is_stale: false },
    } as never);

    render(
      <AgentMonitoringDetails
        queryKey={["agentMonitoring", "user", "tenant", selection] as never}
        scopeLoading={false}
        hasRange
        selectedResource=""
        inventory={[]}
        canViewStatistics={() => false}
        onViewStatistics={vi.fn()}
      />,
      { wrapper }
    );

    const cell = await screen.findByText("Live Agent");
    expect(cell).not.toHaveTextContent("common.deletedAgentSuffix");
  });
});