// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { describe, expect, it } from "vitest";

import { parseTurnMetrics, parseTurnMetricsEvent } from "@/lib/turnMetrics";

describe("conversation turn metrics", () => {
  it("reads the same metrics from live and historical messages", () => {
    const payload = {
      schema_version: 1,
      run_id: "run_123",
      server_e2e_ms: 2400,
      usage: {
        total_tokens: 1200,
        cached_input_tokens: 0,
        coverage: { cache: "complete" },
      },
      context: { auto_compaction_enabled: true },
      compaction: { applied_count: 0, latest: null },
    };
    const result = parseTurnMetrics(payload);
    expect(
      parseTurnMetricsEvent({ assistant_message_id: 1, turn_metrics: payload })
    ).toEqual(result);
    expect(result?.usage.hit).toBe(0);
    expect(result?.context.automatic).toBe(true);
    expect(result?.compaction.latest).toBeNull();
  });

  it("keeps missing values unknown and refuses unknown versions", () => {
    expect(
      parseTurnMetrics({ schema_version: 2, run_id: "run_123" })
    ).toBeUndefined();
    const result = parseTurnMetrics({
      schema_version: 1,
      run_id: "run_123",
      usage: {
        total_tokens: 1200,
        cached_input_tokens: -1,
        coverage: { total: "partial" },
      },
      compaction: { latest: { before_tokens: 100, after_tokens: 101 } },
    });
    expect(result?.usage.totalCoverage).toBe("partial");
    expect(result?.usage.hit).toBeNull();
    expect(result?.compaction.latest).toBeNull();
  });
});
