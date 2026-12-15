// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { TurnMetrics } from "@/app/newchat/ui/turn-metrics";
import { parseTurnMetrics } from "@/lib/turnMetrics";

const state = vi.hoisted(() => ({
  message: {
    metadata: { custom: {} as Record<string, unknown> },
  },
}));

vi.mock("@assistant-ui/react", () => ({
  useAuiState: (select: (value: typeof state) => unknown) => select(state),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { value?: string }) =>
      options?.value === undefined ? key : `${key} ${options.value}`,
    i18n: { language: "en" },
  }),
}));

beforeEach(() => {
  state.message.metadata.custom = {};
});

it("renders no statistics when only legacy step data is present", () => {
  state.message.metadata.custom.stepTokenCounts = [
    { stepInputTokens: 100, stepOutputTokens: 5, duration: 1 },
  ];
  const { container } = render(<TurnMetrics />);
  expect(container).toBeEmptyDOMElement();
});

it("shows finalized server timing and a confirmed zero cache hit rate", () => {
  state.message.metadata.custom.turnMetrics = parseTurnMetrics({
    schema_version: 1,
    run_id: "finalized",
    server_e2e_ms: 2400,
    usage: {
      input_tokens: 100,
      cached_input_tokens: 0,
      uncached_input_tokens: 100,
      coverage: { input: "complete", cache: "complete" },
    },
  });
  render(<TurnMetrics />);
  expect(screen.getByTestId("turn-server-time")).toHaveTextContent("2.40s");
  expect(screen.getByTestId("turn-metrics")).toHaveTextContent(
    "chat.turnMetrics.cacheLabel 0%"
  );
});
