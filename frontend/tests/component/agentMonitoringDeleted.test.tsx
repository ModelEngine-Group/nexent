// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, renderHook, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AgentMonitoringDetails } from "@/app/ops/dashboard/AgentMonitoringDetails";
import {
  agentMonitoringStatusKey,
  useAgentMonitoring,
} from "@/app/ops/dashboard/useAgentMonitoring";
import {
  getAgentMonitoringList,
  getAgentMonitoringStatuses,
} from "@/services/agentMonitoringService";
import type { AgentMonitoringRow } from "@/types/agentMonitoring";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "zh" } }),
}));
vi.mock("@/services/agentMonitoringService", () => ({
  getAgentMonitoringList: vi.fn(),
  getAgentMonitoringStatuses: vi.fn(),
  getAgentMonitoringSummary: vi.fn(),
  getAgentMonitoringTrends: vi.fn(),
}));

const listApi = vi.mocked(getAgentMonitoringList);
const resourceListApi = vi.mocked(getAgentMonitoringStatuses);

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
    token_status: {
      coverage_state: "uncovered",
      data_as_of: null,
      is_stale: false,
    },
    ...overrides,
  } as AgentMonitoringRow;
}

function Wrapper({ children }: { children: ReactNode }) {
  const [client] = useState(() => new QueryClient());
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("agent monitoring deleted-agent display", () => {
  it("invalidates cached tenant statuses on manual refresh", async () => {
    const client = new QueryClient();
    const key = [
      ...agentMonitoringStatusKey("user", "tenant"),
      "target-tenant",
    ];
    client.setQueryData(key, []);
    const { result } = renderHook(
      () => useAgentMonitoring("user", "tenant", null),
      {
        wrapper: ({ children }) => (
          <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
      }
    );

    await result.current.refresh();
    expect(client.getQueryState(key)?.isInvalidated).toBe(true);
  });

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
      token_status: {
        coverage_state: "covered",
        data_as_of: null,
        is_stale: false,
      },
    } as never);

    render(
      <AgentMonitoringDetails
        queryKey={["agentMonitoring", "user", "tenant", selection] as never}
        scopeLoading={false}
        hasRange
        selectedResource=""
        inventory={[]}
        canReadInventory
        canViewStatistics={() => false}
        onViewStatistics={vi.fn()}
      />,
      { wrapper: Wrapper }
    );

    const cell = await screen.findByText(/Gone Agent/);
    expect(cell).toHaveTextContent("common.deletedAgentSuffix");
    expect(
      screen.getByText("ops.monitoring.agent.details.statusDeleted")
    ).toBeInTheDocument();
    expect(resourceListApi).not.toHaveBeenCalled();
  });

  it("reuses availability per tenant and keeps unknown statuses blank", async () => {
    resourceListApi.mockImplementation(async (tenantId) => {
      if (tenantId === "unavailable-lookup") {
        throw new Error("Unavailable");
      }
      return [
        { agent_id: 9, enabled: true, is_available: tenantId === "tenant" },
        { agent_id: 13, enabled: false, is_available: null },
      ];
    });
    listApi.mockResolvedValue({
      data: {
        items: [
          row({
            agent_id: 9,
            display_name: "Live Agent",
            is_current: true,
            current_version_no: 2,
          }),
          row({
            agent_id: 10,
            display_name: "Draft Agent",
            is_current: true,
            current_version_no: null,
          }),
          row({ agent_id: 11, display_name: "Historical Agent" }),
          row({
            agent_id: 13,
            display_name: "Disabled Agent",
            is_current: true,
            current_version_no: 3,
          }),
          row({
            agent_id: 12,
            display_name: "Agent without version metadata",
            is_current: true,
          }),
          row({
            tenant_id: "other-tenant",
            agent_id: 9,
            display_name: "Unavailable Agent",
            is_current: true,
            current_version_no: 2,
          }),
          row({
            tenant_id: "unavailable-lookup",
            agent_id: 9,
            display_name: "Agent with failed availability lookup",
            is_current: true,
            current_version_no: 2,
          }),
        ],
        total: 7,
        current_agent_count: 6,
      },
      coverage_state: "covered",
      data_as_of: null,
      is_stale: false,
      token_status: {
        coverage_state: "covered",
        data_as_of: null,
        is_stale: false,
      },
    } as never);

    const detailsFor = (startDate: string) => (
      <AgentMonitoringDetails
        queryKey={[
          "agentMonitoring",
          "user",
          "tenant",
          { ...selection, startDate },
        ]}
        scopeLoading={false}
        hasRange
        selectedResource=""
        inventory={[]}
        canReadInventory
        canViewStatistics={() => false}
        onViewStatistics={vi.fn()}
      />
    );
    const { rerender } = render(detailsFor(selection.startDate), {
      wrapper: Wrapper,
    });

    const cell = await screen.findByText("Live Agent");
    expect(cell).not.toHaveTextContent("common.deletedAgentSuffix");
    expect(
      await screen.findByText("mcpConfig.status.available")
    ).toBeInTheDocument();
    expect(
      await screen.findByText("mcpConfig.status.unavailable")
    ).toBeInTheDocument();
    expect(
      screen.getByText("ops.monitoring.agent.details.statusUnpublished")
    ).toBeInTheDocument();
    expect(
      screen.getByText("ops.monitoring.agent.details.statusDisabled")
    ).toBeInTheDocument();
    expect(
      screen.getAllByTitle("ops.monitoring.agent.details.statusMissing")
    ).toHaveLength(3);
    // An unsuccessful status request has no reusable result.
    const callsToTenant = () =>
      resourceListApi.mock.calls.filter(([tenantId]) => tenantId === "tenant");
    expect(callsToTenant()).toHaveLength(1);
    rerender(detailsFor("2026-11-16"));
    await waitFor(() => expect(listApi).toHaveBeenCalledTimes(4));
    expect(
      await screen.findByText("mcpConfig.status.available")
    ).toBeInTheDocument();
    expect(callsToTenant()).toHaveLength(1);
  });
});
