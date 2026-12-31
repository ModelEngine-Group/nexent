// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { CompactionSummaryPanel } from "@/app/ops/dashboard/components/shared/CompactionSummaryPanel";
import type { CompactionSummary } from "@/types/compactionMonitoring";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));

it("keeps genuine zero counts and missing savings distinct without Agent drilldown", () => {
  const summary: CompactionSummary = {
    coverage_state: "covered",
    data_as_of: null,
    is_stale: false,
    data: {
      known_turn_count: 1,
      compressed_turn_count: 0,
      compressed_turn_rate: 0,
      applied_count: 0,
      token_savings_amount: null,
      token_savings_rate: null,
      savings_sample_count: 0,
      sample_dates: ["2026-12-18"],
    },
  };
  render(
    <CompactionSummaryPanel
      summary={summary}
      loading={false}
      failed={false}
      hasRange
      onRetry={vi.fn()}
    />
  );
  expect(screen.getByText("0%")).toBeInTheDocument();
  expect(screen.getByText("0")).toBeInTheDocument();
  expect(screen.getAllByText("—")).toHaveLength(2);
  expect(
    screen.queryByRole("button", {
      name: "ops.monitoring.compaction.drilldown",
    })
  ).not.toBeInTheDocument();
});

it("retains missing values and retries an unavailable overview read", () => {
  const retry = vi.fn();
  const { rerender } = render(
    <CompactionSummaryPanel
      loading={false}
      failed={false}
      hasRange
      onRetry={retry}
    />
  );
  expect(screen.getAllByText("—")).toHaveLength(4);
  rerender(
    <CompactionSummaryPanel loading={false} failed hasRange onRetry={retry} />
  );
  expect(screen.getByRole("alert")).toHaveTextContent("ops.loadError");
  fireEvent.click(screen.getByRole("button", { name: "common.refresh" }));
  expect(retry).toHaveBeenCalledOnce();
});
