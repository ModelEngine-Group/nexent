// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MonitoringOverview } from "@/app/ops/dashboard/components/overview/MonitoringOverview";
import { countOverviewResources } from "@/app/ops/dashboard/components/overview/overviewCounts";
import { LatencyPercentiles } from "@/app/ops/dashboard/components/shared/LatencyPercentiles";
import { fetchWithAuth } from "@/lib/auth";
import { getLatencyPercentiles } from "@/services/latencyMonitoringService";
import { getModelMonitoringTrends } from "@/services/modelMonitoringService";
import { listOperationsResources } from "@/services/operationsService";
import type { OperationsResource } from "@/types/operations";

vi.mock("@/lib/auth", () => ({ fetchWithAuth: vi.fn() }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));

const agent: OperationsResource = {
  kind: "agent",
  tenant_id: "a",
  id: 1,
  name: "Support",
};
const model: OperationsResource = {
  kind: "model",
  tenant_id: "a",
  id: 1,
  name: "Text",
};

describe("Overview current resources", () => {
  it("counts each tenant-qualified identity once within its kind", () => {
    expect(
      countOverviewResources([
        agent,
        { ...agent, name: "Renamed" },
        { ...agent, tenant_id: "b" },
        model,
        { ...agent, kind: "mcp" },
        { ...agent, kind: "knowledge" },
      ])
    ).toEqual({ agent: 2, model: 1 });
    expect(countOverviewResources([])).toEqual({ agent: 0, model: 0 });
  });

  it("replaces a cached Skill count with the error state after a failed refresh", async () => {
    const fetch = vi.mocked(fetchWithAuth);
    fetch.mockReset();
    fetch
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ data: { current_skill_count: 0 } }))
      )
      .mockRejectedValueOnce(new Error("Skill count unavailable"));
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const directories = {
      tenant: "a",
      mcpCatalog: { isError: false, isFetching: false },
      mcpServiceCount: 0,
      scope: { isError: false },
      inventory: {
        data: [agent, model],
        isError: false,
        isPending: false,
        isFetching: false,
      },
    } as ComponentProps<typeof MonitoringOverview>["directories"];
    render(
      <QueryClientProvider client={queryClient}>
        <MonitoringOverview
          userId="operator"
          userTenant="a"
          directories={directories}
          canReadInventory
          scopeLabel="tenant-a"
          range={null}
          dateControls={null}
          dateLabel={null}
        />
      </QueryClientProvider>
    );
    const card = within(
      screen.getByText("ops.monitoring.count.skill").parentElement!
    );
    expect(await card.findByText("0")).toBeVisible();
    const mcpCard = within(
      screen.getByText("ops.monitoring.count.mcp").parentElement!
    );
    expect(mcpCard.getByText("0")).toBeVisible();
    await act(async () => {
      await queryClient.refetchQueries({ queryKey: ["monitoringOverview"] });
    });
    expect(await card.findByText("ops.loadError")).toBeVisible();
    expect(card.queryByText("0")).not.toBeInTheDocument();
  });
});

describe("Overview requests", () => {
  const fetch = vi.mocked(fetchWithAuth);
  const signal = new AbortController().signal;
  const scope = {
    tenantId: "a&b",
    startDate: "2026-11-17",
    endDate: "2026-11-23",
  };

  beforeEach(() => fetch.mockReset());

  it("reads every inventory page by tenant with no date filter", async () => {
    fetch
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ data: { items: [agent], total: 101 } }))
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ data: { items: [model], total: 101 } }))
      );
    const data = await listOperationsResources(scope.tenantId, signal);
    expect(countOverviewResources(data)).toEqual({ agent: 1, model: 1 });
    expect(fetch.mock.calls).toEqual([
      ["/api/ops/resources?page_size=100&tenant_id=a%26b&page=1", { signal }],
      ["/api/ops/resources?page_size=100&tenant_id=a%26b&page=2", { signal }],
    ]);
  });

  it("reads daily request counts and retains missing values, zero and publication metadata", async () => {
    const payload = {
      coverage_state: "partial",
      data_as_of: "2026-11-23T06:01:02Z",
      is_stale: true,
      data: [
        { statistic_date: "2026-11-17", request_count: null },
        { statistic_date: "2026-11-18", request_count: 0 },
      ],
    };
    fetch.mockResolvedValueOnce(new Response(JSON.stringify(payload)));
    await expect(getModelMonitoringTrends(scope, signal)).resolves.toEqual(
      payload
    );
    expect(fetch).toHaveBeenCalledWith(
      "/api/ops/v1/monitoring/models/trends?start_date=2026-11-17&end_date=2026-11-23&tenant_id=a%26b",
      { signal }
    );
  });

  it("omits the tenant for all-tenant reads and propagates failures", async () => {
    const error = new Error("Model monitoring unavailable");
    fetch.mockRejectedValueOnce(error);
    await expect(
      getModelMonitoringTrends({ ...scope, tenantId: null }, signal)
    ).rejects.toBe(error);
    expect(fetch).toHaveBeenCalledWith(
      "/api/ops/v1/monitoring/models/trends?start_date=2026-11-17&end_date=2026-11-23",
      { signal }
    );
  });
});

describe("Overview trend empty states", () => {
  const fetch = vi.mocked(fetchWithAuth);

  // Regression (ops dashboard feedback): with a custom range holding no data,
  // the MCP trend card rendered "—" (uncovered coverage) while the agent,
  // model and skill cards showed the shared "no data" state. All four cards
  // must use the same empty description.
  it("shows the shared empty description for every trend card when the range has no data", async () => {
    fetch.mockReset();
    fetch.mockImplementation((url: unknown) => {
      const path = String(url);
      if (path.includes("mcp-tools/overview")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              coverage_state: "uncovered",
              data: { calls_trend: [] },
            })
          )
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ data: [] })));
    });
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const directories = {
      tenant: "a",
      mcpCatalog: { isError: false, isFetching: false },
      mcpServiceCount: 0,
      scope: { isError: false },
      inventory: {
        data: [agent, model],
        isError: false,
        isPending: false,
        isFetching: false,
      },
    } as ComponentProps<typeof MonitoringOverview>["directories"];
    render(
      <QueryClientProvider client={queryClient}>
        <MonitoringOverview
          userId="operator"
          userTenant="a"
          directories={directories}
          canReadInventory
          scopeLabel="tenant-a"
          range={["2026-11-01", "2026-11-15"]}
          dateControls={null}
          dateLabel={null}
        />
      </QueryClientProvider>
    );

    for (const key of ["agentTrend", "modelTrend", "mcpTrend", "skillTrend"]) {
      const title = await screen.findByText(`ops.monitoring.overview.${key}`);
      const panel = title.closest("section")!;
      expect(await within(panel).findByText("ops.empty")).toBeVisible();
      expect(within(panel).queryByText("—")).not.toBeInTheDocument();
    }
  });
});

describe("Latency percentile monitoring", () => {
  it("passes the scoped MCP service, tool, and cancellation signal to the percentiles endpoint", async () => {
    const fetch = vi.mocked(fetchWithAuth);
    const signal = new AbortController().signal;
    const payload = {
      data: {
        summary: { sample_count: 0, p50_ms: null, p95_ms: null, p99_ms: null },
        days: [],
      },
    };
    fetch.mockReset();
    fetch.mockResolvedValueOnce(new Response(JSON.stringify(payload)));
    const scope = {
      tenantId: "a&b",
      startDate: "2026-12-01",
      endDate: "2026-12-03",
      serverId: 4,
      toolName: "tool/lookup",
      resourceGroup: "ungrouped",
    };
    await expect(
      getLatencyPercentiles("mcp_duration", scope, signal)
    ).resolves.toEqual(payload);
    const [url, options] = fetch.mock.calls[0];
    const parsed = new URL(url, "http://localhost");
    expect(parsed.pathname).toBe("/api/ops/v1/monitoring/latency-percentiles");
    expect(Object.fromEntries(parsed.searchParams)).toEqual({
      metric: "mcp_duration",
      tenant_id: "a&b",
      start_date: "2026-12-01",
      end_date: "2026-12-03",
      server_id: "4",
      tool_name: "tool/lookup",
      resource_group: "ungrouped",
    });
    expect(options?.signal).toBe(signal);
  });

  it("shows the unavailable state and lets the operator retry it", () => {
    const retry = vi.fn();
    render(
      <LatencyPercentiles
        metric="mcp_duration"
        metrics={["mcp_duration"]}
        onChange={vi.fn()}
        failed
        loading={false}
        hasRange
        onRetry={retry}
      />
    );
    expect(screen.getByText("ops.loadError")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "common.refresh" }));
    expect(retry).toHaveBeenCalledOnce();
  });
});
