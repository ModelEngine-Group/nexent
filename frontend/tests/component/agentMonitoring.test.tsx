// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  agentMonitoringSelection,
  formatAgentMetric,
  getAgentOutcomeDistribution,
  getAgentRankingValue,
  getAgentSuccessRate,
  getAgentTrendValue,
  successSampleCount,
} from "@/app/ops/dashboard/agentMonitoringValues";
import { fetchWithAuth } from "@/lib/auth";
import {
  getAgentMonitoringList,
  getAgentMonitoringRankings,
  getAgentMonitoringStatuses,
  getAgentMonitoringSummary,
  getAgentMonitoringTrends,
} from "@/services/agentMonitoringService";
import type { AgentMonitoringDay } from "@/types/agentMonitoring";

vi.mock("@/lib/auth", () => ({ fetchWithAuth: vi.fn() }));

const range = ["2026-11-17", "2026-11-23"] as [string, string];
const noExecutions: AgentMonitoringDay = {
  statistic_date: range[0],
  execution_count: 0,
  succeeded_count: 0,
  failed_count: 0,
  success_rate: null,
  coverage_state: "covered",
  tokens: { total_tokens: null },
  token_status: {
    coverage_state: "uncovered",
    data_as_of: null,
    is_stale: false,
  },
};

describe("Agent monitoring values", () => {
  it("uses a selected Agent's tenant and suppresses invalid request scopes", () => {
    expect(agentMonitoringSelection(undefined, range, "")).toBeNull();
    expect(agentMonitoringSelection("a", null, "")).toBeNull();
    expect(
      agentMonitoringSelection(null, range, "12", { id: 8, tenant_id: "b" })
    ).toEqual({
      tenantId: "b",
      agentId: 8,
      groupIds: [],
      resourceGroup: "12",
      startDate: range[0],
      endDate: range[1],
    });
    expect(agentMonitoringSelection(null, range, "")?.tenantId).toBeNull();
  });

  it("preserves exact Token values, unknown values, and known zero", () => {
    expect(formatAgentMetric("9007199254740993", "total_tokens", "en")).toBe(
      "9,007,199,254,740,993"
    );
    expect(formatAgentMetric("0", "total_tokens", "en")).toBe("0");
    expect(formatAgentMetric(null, "total_tokens", "en")).toBe("—");
    expect(getAgentTrendValue(noExecutions, "total_tokens")).toBeNull();
    expect(getAgentTrendValue(noExecutions, "execution_count")).toBe(0);
    expect(
      getAgentTrendValue(
        { ...noExecutions, execution_count: null },
        "execution_count"
      )
    ).toBeNull();
  });

  it("shows no rate for zero or missing samples and retains a true 0% rate", () => {
    expect(successSampleCount(noExecutions)).toBe(0);
    expect(
      getAgentSuccessRate({ ...noExecutions, success_rate: 0 })
    ).toBeNull();
    expect(
      getAgentSuccessRate({
        ...noExecutions,
        failed_count: null,
        success_rate: 0,
      })
    ).toBeNull();
    const failed = { ...noExecutions, failed_count: 2, success_rate: 0 };
    expect(successSampleCount(failed)).toBe(2);
    expect(getAgentTrendValue(failed, "success_rate")).toBe(0);
    expect(formatAgentMetric(0, "success_rate", "en")).toBe("0%");
  });

  it("uses only success and failure counts for outcome shares", () => {
    expect(
      getAgentOutcomeDistribution({
        ...noExecutions,
        execution_count: 10,
        succeeded_count: 3,
        failed_count: 1,
        success_rate: null,
      })
    ).toEqual({
      samples: 4,
      succeeded: 3,
      failed: 1,
      succeededShare: 0.75,
      failedShare: 0.25,
    });
    expect(
      getAgentOutcomeDistribution({ ...noExecutions, failed_count: 2 })
    ).toMatchObject({
      succeededShare: 0,
      failedShare: 1,
    });
    expect(getAgentOutcomeDistribution(noExecutions)).toBeNull();
    expect(
      getAgentOutcomeDistribution({
        ...noExecutions,
        succeeded_count: 3,
        failed_count: null,
      })
    ).toBeNull();
  });

  it("preserves historical Token-only ranking rows and known zero", () => {
    const row = {
      tenant_id: "a",
      agent_id: 2,
      is_current: false,
      metrics: null,
      tokens: {
        total_tokens: {
          value: "9007199254740993",
          known_count: 1,
          eligible_count: 1,
          coverage_rate: 1,
        },
      },
    };
    expect(getAgentRankingValue(row, "total_tokens")).toBe("9007199254740993");
    expect(getAgentRankingValue(row, "execution_count")).toBeNull();
    expect(
      getAgentRankingValue({ ...row, metrics: noExecutions }, "execution_count")
    ).toBe(0);
    expect(
      getAgentRankingValue({ ...row, tokens: undefined }, "total_tokens")
    ).toBeNull();
  });
});

describe("Agent monitoring requests", () => {
  const fetch = vi.mocked(fetchWithAuth);
  const signal = new AbortController().signal;
  const selection = {
    ...agentMonitoringSelection("a&b", range, "", {
      id: 8,
      tenant_id: "a&b",
    })!,
    groupIds: [12],
  };
  const list = {
    page: 3,
    pageSize: 10,
    search: "运维 & Support",
    sortBy: "total_tokens",
    descending: false,
  } as const;

  beforeEach(() => fetch.mockReset());

  it("reads the authorized status projection and rejects legacy directory rows", async () => {
    const statuses = [{ agent_id: 8, enabled: false, is_available: null }];
    fetch.mockResolvedValueOnce(
      new Response(JSON.stringify({ data: statuses }))
    );
    await expect(getAgentMonitoringStatuses("a&b", signal)).resolves.toEqual(
      statuses
    );
    expect(fetch).toHaveBeenCalledWith(
      "/api/agent/list?tenant_id=a%26b&monitoring_status_only=true",
      { signal }
    );

    fetch.mockResolvedValueOnce(new Response(JSON.stringify(statuses)));
    await expect(getAgentMonitoringStatuses("a&b", signal)).rejects.toThrow(
      "Agent monitoring statuses are unavailable"
    );
  });

  it("sends the resource group independently of the caller group filter", async () => {
    fetch.mockResolvedValueOnce(new Response(JSON.stringify({ data: {} })));
    await getAgentMonitoringSummary(
      agentMonitoringSelection("a", range, "ungrouped")!,
      signal
    );
    const params = new URL(
      String(fetch.mock.calls[0]?.[0]),
      "http://localhost"
    );
    expect(params.searchParams.get("resource_group")).toBe("ungrouped");
    expect(params.searchParams.has("group_ids")).toBe(false);
  });

  it("uses the existing summary and trend paths with the complete scope and cancellation", async () => {
    const payload = { data: [], coverage_state: "partial", is_stale: true };
    fetch.mockImplementation(async () => new Response(JSON.stringify(payload)));
    expect(
      await getAgentMonitoringSummary(
        { ...selection, groupIds: [12, 14] },
        signal
      )
    ).toEqual(payload);
    expect(
      await getAgentMonitoringTrends(
        agentMonitoringSelection(null, range, "")!,
        signal
      )
    ).toEqual(payload);
    expect(fetch).toHaveBeenNthCalledWith(
      1,
      "/api/ops/v1/monitoring/agents/summary?start_date=2026-11-17&end_date=2026-11-23&tenant_id=a%26b&agent_id=8&group_ids=12&group_ids=14",
      { signal }
    );
    expect(fetch).toHaveBeenNthCalledWith(
      2,
      "/api/ops/v1/monitoring/agents/trends?start_date=2026-11-17&end_date=2026-11-23",
      { signal }
    );
  });

  it("preserves authenticated request errors for the corresponding query", async () => {
    const error = new Error("Service unavailable");
    fetch.mockRejectedValueOnce(error);
    await expect(getAgentMonitoringSummary(selection, signal)).rejects.toBe(
      error
    );
  });

  it("reads the list with encoded search, scope, metric sorting and pagination", async () => {
    const payload = {
      data: {
        items: [{ tokens: { total_tokens: { value: "9007199254740993" } } }],
        total: 21,
      },
      coverage_state: "partial",
    };
    fetch.mockResolvedValueOnce(new Response(JSON.stringify(payload)));
    await expect(
      getAgentMonitoringList(selection, list, signal)
    ).resolves.toEqual(payload);
    expect(fetch).toHaveBeenCalledWith(
      "/api/ops/v1/monitoring/agents?start_date=2026-11-17&end_date=2026-11-23&page=3&page_size=10&sort_by=total_tokens&descending=false&search=%E8%BF%90%E7%BB%B4+%26+Support&tenant_id=a%26b&agent_id=8&group_ids=12",
      { signal }
    );
  });

  it("omits empty search and propagates list failures", async () => {
    const error = new Error("List unavailable");
    fetch.mockRejectedValueOnce(error);
    await expect(
      getAgentMonitoringList(selection, { ...list, search: "" }, signal)
    ).rejects.toBe(error);
    expect(fetch.mock.calls[0]?.[0]).not.toContain("search=");
  });

  it("uses the ranking endpoint with the active metric, repeated groups and cancellation", async () => {
    const payload = {
      data: [{ agent_id: 4 }, { agent_id: 2 }],
      coverage_state: "partial",
    };
    fetch.mockResolvedValueOnce(new Response(JSON.stringify(payload)));
    const scope = { ...selection, agentId: null, groupIds: [12, 14] };
    await expect(
      getAgentMonitoringRankings(scope, "success_rate", signal)
    ).resolves.toEqual(payload);
    expect(fetch).toHaveBeenCalledWith(
      "/api/ops/v1/monitoring/agents/rankings?start_date=2026-11-17&end_date=2026-11-23&metric=success_rate&tenant_id=a%26b&group_ids=12&group_ids=14",
      { signal }
    );
    const error = new Error("Rankings unavailable");
    fetch.mockRejectedValueOnce(error);
    await expect(
      getAgentMonitoringRankings(scope, "total_tokens", signal)
    ).rejects.toBe(error);
  });
});
