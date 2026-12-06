// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { PublicationStatus } from "@/app/ops/dashboard/AgentMonitoringStatus";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

it.each(["covered", "partial", "uncovered"] as const)(
  "keeps %s coverage and backlog warnings without presenting the oldest snapshot as current data",
  (coverage) => {
    const { container } = render(
      <PublicationStatus
        label="Trend status"
        publication={{
          coverage_state: coverage,
          data_as_of: "2026-12-02T08:21:55Z",
          is_stale: true,
        }}
      />
    );
    expect(screen.getByText("Trend status")).toBeVisible();
    expect(
      screen.getByText(`ops.monitoring.agent.coverage.${coverage}`)
    ).toBeVisible();
    expect(screen.getByText("ops.monitoring.agent.stale")).toBeVisible();
    expect(container).not.toHaveTextContent("ops.monitoring.agent.publishedAt");
    expect(container).not.toHaveTextContent("2026-12-02");
  }
);

it("does not show a backlog warning or a placeholder date when there is no pending publication", () => {
  const { container } = render(
    <PublicationStatus
      label="Trend status"
      publication={{
        coverage_state: "covered",
        data_as_of: null,
        is_stale: false,
      }}
    />
  );
  expect(
    screen.getByText("ops.monitoring.agent.coverage.covered")
  ).toBeVisible();
  expect(
    screen.queryByText("ops.monitoring.agent.stale")
  ).not.toBeInTheDocument();
  expect(container).not.toHaveTextContent("ops.monitoring.agent.publishedAt");
  expect(container).not.toHaveTextContent("—");
});
