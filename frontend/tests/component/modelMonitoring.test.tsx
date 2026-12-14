// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { getModelMetric } from "@/app/ops/dashboard/components/model/modelMonitoringValues";
import { formatCompactMonitoringTokens } from "@/app/ops/dashboard/components/shared/formatMonitoringTokens";
import {
  formatMonitoringTableNumber,
  formatMonitoringTableRate,
  MonitoringTokenCell,
} from "@/app/ops/dashboard/components/shared/monitoringTableValues";
import { fetchWithAuth } from "@/lib/auth";
import {
  getModelMonitoringList,
  getModelMonitoringSummary,
  getModelMonitoringTrends,
} from "@/services/modelMonitoringService";
import type { ModelListRequest } from "@/types/modelMonitoring";

vi.mock("@/lib/auth", () => ({ fetchWithAuth: vi.fn() }));

it("formats detail metrics with at most two decimal places", () => {
  expect(formatMonitoringTableNumber(532.571, "zh")).toBe("532.57");
  expect(formatMonitoringTableNumber(78973.5, "zh")).toBe("78,973.5");
  expect(formatMonitoringTableNumber(12345, "zh")).toBe("12,345");
  expect(formatMonitoringTableNumber(null, "zh")).toBe("—");
  expect(formatMonitoringTableRate(0, "zh")).toBe("0%");
  expect(formatMonitoringTableRate(0.00005, "zh")).toBe("<0.01%");
  expect(formatMonitoringTableRate(0.0001, "zh")).toBe("0.01%");
  expect(formatMonitoringTableRate(1, "zh")).toBe("100%");
});

it("shortens large table Token counts and preserves exact hover text", () => {
  render(
    <>
      <MonitoringTokenCell value="9999" language="zh" className="" />
      <MonitoringTokenCell value="370181" language="zh" className="" />
      <MonitoringTokenCell
        value="9007199254740993"
        language="zh"
        className=""
      />
      <MonitoringTokenCell value="0" language="zh" className="" />
      <MonitoringTokenCell value={null} language="zh" className="" />
    </>
  );
  expect(screen.getByText("9,999")).not.toHaveAttribute("title");
  expect(screen.getByTitle("370,181")).toHaveTextContent("37.02 万");
  expect(screen.getByTitle("9,007,199,254,740,993")).toHaveTextContent(
    "9,007.2 万亿"
  );
  expect(screen.getByText("0")).toBeInTheDocument();
  expect(screen.getByText("—")).toBeInTheDocument();
});

it("compacts Token cards with localized units and exact decimal rounding", () => {
  expect(formatCompactMonitoringTokens("8253321", "zh-CN")).toBe("825.33 万");
  expect(formatCompactMonitoringTokens("99999999", "zh")).toBe("1 亿");
  expect(formatCompactMonitoringTokens("9007199254740993", "zh")).toBe(
    "9,007.2 万亿"
  );
  expect(formatCompactMonitoringTokens("8253321", "en")).toBe("8.25 M");
  expect(formatCompactMonitoringTokens("999", "zh")).toBe("999");
  expect(formatCompactMonitoringTokens("0", "zh")).toBe("0");
  expect(formatCompactMonitoringTokens(null, "zh")).toBe("—");
});

describe("Model monitoring list requests", () => {
  const fetch = vi.mocked(fetchWithAuth);
  const signal = new AbortController().signal;
  const scope = {
    tenantId: "a&b",
    startDate: "2026-11-17",
    endDate: "2026-11-23",
    modelId: 2,
    groupIds: [10, 20],
  };
  const list: ModelListRequest = {
    page: 2,
    pageSize: 10,
    search: "Qwen & DeepSeek",
    sortBy: "total_tokens",
    descending: false,
  };

  beforeEach(() => fetch.mockReset());

  it("sends scoped paged search and sort and returns the server payload", async () => {
    const payload = {
      data: { items: [], total: 0 },
      coverage_state: "partial",
    };
    fetch.mockResolvedValueOnce(new Response(JSON.stringify(payload)));
    await expect(getModelMonitoringList(scope, list, signal)).resolves.toEqual(
      payload
    );
    expect(fetch).toHaveBeenCalledWith(
      "/api/ops/v1/monitoring/models?start_date=2026-11-17&end_date=2026-11-23&tenant_id=a%26b&model_id=2&group_ids=10&group_ids=20&page=2&page_size=10&search=Qwen+%26+DeepSeek&sort_by=total_tokens&descending=false",
      { signal }
    );
  });

  it("omits cleared search and unselected filters and retains the request error", async () => {
    const error = new Error("Model list unavailable");
    fetch.mockRejectedValueOnce(error);
    await expect(
      getModelMonitoringList(
        { ...scope, tenantId: null, modelId: null, groupIds: [] },
        { ...list, page: 1, search: "", descending: true },
        signal
      )
    ).rejects.toBe(error);
    expect(fetch).toHaveBeenCalledWith(
      "/api/ops/v1/monitoring/models?start_date=2026-11-17&end_date=2026-11-23&page=1&page_size=10&sort_by=total_tokens&descending=true",
      { signal }
    );
  });

  it("uses the same reporting scope for summary and trends", async () => {
    fetch.mockImplementation(
      async () => new Response(JSON.stringify({ data: [] }))
    );
    await getModelMonitoringSummary(scope, signal);
    await getModelMonitoringTrends(scope, signal);
    const params =
      "start_date=2026-11-17&end_date=2026-11-23&tenant_id=a%26b&model_id=2&group_ids=10&group_ids=20";
    expect(fetch.mock.calls).toEqual([
      [`/api/ops/v1/monitoring/models/summary?${params}`, { signal }],
      [`/api/ops/v1/monitoring/models/trends?${params}`, { signal }],
    ]);
  });
});

it("keeps known zero and exact Tokens and hides rates without eligible samples", () => {
  const counts = {
    request_count: 0,
    total_tokens: {
      value: "9007199254740993",
      known_count: 1,
      eligible_count: 1,
      coverage_rate: 1,
    },
    error_count: 0,
    error_eligible_count: 0,
    error_rate: 0,
  };
  expect(getModelMetric(counts, "tokens")).toBe("9007199254740993");
  expect(
    getModelMetric({ ...counts, total_tokens: null }, "tokens")
  ).toBeNull();
  expect(getModelMetric(counts, "requests")).toBe(0);
  expect(getModelMetric(counts, "errorRate")).toBeNull();
  expect(
    getModelMetric({ ...counts, error_eligible_count: 1 }, "errorRate")
  ).toBe(0);
});
