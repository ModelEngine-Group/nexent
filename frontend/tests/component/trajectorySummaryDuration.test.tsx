// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { TrajectorySummary } from "@/app/observability/components/TrajectorySummary";
import { recordsPage } from "./trajectoryFixtures";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { count?: number }) =>
      options?.count === undefined ? key : `${key}:${options.count}`,
  }),
}));

vi.mock("@/app/observability/components/TrajectoryPresentation", () => ({
  nodeDuration: (value: number | null | undefined) => String(value ?? "—"),
}));

const executionCard = () =>
  within(screen.getByText("trajectory.runDuration").closest("section")!);

describe("trajectory execution duration summary", () => {
  it("uses execution percentiles and samples instead of conversation totals", () => {
    const summary = recordsPage().summary;
    summary.duration = {
      mean_ms: 2000,
      p50_ms: 1000,
      p90_ms: 258600,
      p99_ms: 300000,
      sample_count: 40,
    };
    summary.conversation_duration = {
      p50_ms: 600000,
      p90_ms: 3600000,
      p99_ms: 28275200,
      sample_count: 5,
    };
    render(<TrajectorySummary summary={summary} />);
    const card = executionCard();
    for (const value of ["1 s", "258.6 s", "300 s"]) {
      expect(card.getByText(value)).toBeVisible();
    }
    expect(card.getByText("trajectory.samples:40")).toBeVisible();
    expect(card.queryByText("28,275.2 s")).not.toBeInTheDocument();
    expect(screen.getByTitle("trajectory.runDurationHint")).toBeVisible();
  });

  it("shows execution metrics when conversation totals are absent", () => {
    const summary = recordsPage().summary;
    delete summary.conversation_duration;
    render(<TrajectorySummary summary={summary} />);
    const card = executionCard();
    expect(card.getByText("4 s")).toBeVisible();
    expect(card.getByText("trajectory.samples:40")).toBeVisible();
  });

  it("labels filtered totals and explains incomplete historical TTFT projection", () => {
    const summary = recordsPage().summary;
    summary.scope_type = "filtered";
    summary.coverage = {
      complete: false,
      reasons: ["ttft_projection_pending"],
    };
    render(<TrajectorySummary summary={summary} />);
    expect(screen.getByRole("status")).toHaveTextContent(
      "trajectory.statisticsFiltered"
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "trajectory.statisticsTtftPreparing"
    );
    expect(executionCard().getByText("4 s")).toBeVisible();
  });

  it("keeps zero and missing execution values distinct without conversation fallback", () => {
    const summary = recordsPage().summary;
    summary.duration = {
      mean_ms: null,
      p50_ms: 0,
      p90_ms: null,
      p99_ms: null,
      sample_count: 0,
    };
    render(<TrajectorySummary summary={summary} />);
    const card = executionCard();
    expect(card.getByText("0 s")).toBeVisible();
    expect(card.getAllByText("— s")).toHaveLength(2);
    expect(card.getByText("trajectory.samples:0")).toBeVisible();
    expect(card.queryByText("4 s")).not.toBeInTheDocument();
  });

  it.each([undefined, { ...recordsPage().summary, complete: false }])(
    "withholds percentiles and sample counts until statistics are complete",
    (summary) => {
      render(<TrajectorySummary summary={summary} />);
      const card = executionCard();
      expect(card.getAllByText("— s")).toHaveLength(3);
      expect(card.getByText("trajectory.samplesUnknown")).toBeVisible();
    }
  );
});
