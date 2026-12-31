// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { AgentMonitoringDetails } from "@/app/ops/dashboard/AgentMonitoringDetails";
import { ModelMonitoringDetails } from "@/app/ops/dashboard/components/model/ModelMonitoringDetails";
import { getAgentMonitoringList } from "@/services/agentMonitoringService";
import { getModelMonitoringList } from "@/services/modelMonitoringService";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/services/agentMonitoringService", () => ({
  getAgentMonitoringList: vi.fn(),
  getAgentMonitoringStatuses: vi.fn(),
}));
vi.mock("@/services/modelMonitoringService", () => ({
  getModelMonitoringList: vi.fn(),
}));

beforeEach(() => vi.clearAllMocks());

function response(firstAnswer: boolean) {
  const items = ["a", "b"].map((tenant, index) => ({
    tenant_id: tenant,
    agent_id: 7,
    model_id: 7,
    name: `Resource ${tenant}`,
    display_name: `Resource ${tenant}`,
    model_name: `Resource ${tenant}`,
    is_current: false,
    metrics: null,
    tokens: { total_tokens: null },
    latency_percentiles: {
      sample_count: 2,
      p50_ms: (firstAnswer ? 1000 : 100) + index,
      p95_ms: 2000,
      p99_ms: 3000,
    },
  }));
  return {
    data: { items: firstAnswer ? items.reverse() : items, total: 2 },
    coverage_state: "covered",
  };
}

it.each(["agent", "model"])(
  "pairs each average with its matching percentile column for %s",
  async (kind) => {
    const api = vi.mocked(
      kind === "agent" ? getAgentMonitoringList : getModelMonitoringList
    );
    api.mockImplementation(
      async (_selection, _request, _signal, metric) =>
        response(metric?.endsWith("_ttft") === true) as never
    );
    const selection = {
      tenantId: null,
      startDate: "2026-12-11",
      endDate: "2026-12-17",
      agentId: null,
      modelId: null,
      groupIds: [],
    };
    const queryKey = [kind, "user", "tenant", selection] as const;
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        {kind === "agent" ? (
          <AgentMonitoringDetails
            queryKey={queryKey as never}
            scopeLoading={false}
            hasRange
            selectedResource=""
            inventory={[]}
            canReadInventory={false}
            canViewStatistics={() => false}
            onViewStatistics={vi.fn()}
          />
        ) : (
          <ModelMonitoringDetails
            queryKey={queryKey}
            scopeLoading={false}
            hasRange
            onViewStatistics={vi.fn()}
          />
        )}
      </QueryClientProvider>
    );
    const prefix = "ops.monitoring." + kind + ".details.";
    const firstResponse = kind === "agent" ? "firstAnswer" : "firstToken";
    const headers = (await screen.findAllByRole("columnheader")).map(
      (header) => header.textContent
    );
    const firstAverage = headers.indexOf(prefix + "duration");
    expect(firstAverage).toBeGreaterThanOrEqual(0);
    expect(headers.slice(firstAverage, firstAverage + 4)).toEqual([
      prefix + "duration",
      prefix + "durationPercentiles",
      prefix + firstResponse,
      prefix + firstResponse + "Percentiles",
    ]);
    const first = (await screen.findAllByText("Resource a"))[0].closest("tr")!;
    expect(within(first).getByText("P50 100")).toBeInTheDocument();
    expect(await within(first).findByText("P50 1,000")).toBeInTheDocument();
    const second = screen.getAllByText("Resource b")[0].closest("tr")!;
    expect(within(second).getByText("P50 101")).toBeInTheDocument();
    expect(within(second).getByText("P50 1,001")).toBeInTheDocument();
    expect(api.mock.calls.map((call) => call[3])).toEqual(
      expect.arrayContaining([`${kind}_duration`, `${kind}_ttft`])
    );
  }
);
