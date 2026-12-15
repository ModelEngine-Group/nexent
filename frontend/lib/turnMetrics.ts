// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export type Coverage = "complete" | "partial" | "unknown";

const record = (value: unknown): Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};

const count = (value: unknown): number | null =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? value
    : null;

const coverage = (value: unknown): Coverage =>
  value === "complete" || value === "partial" ? value : "unknown";

export function parseTurnMetrics(value: unknown) {
  const raw = record(value);
  if (
    raw.schema_version !== 1 ||
    typeof raw.run_id !== "string" ||
    !raw.run_id
  ) {
    return undefined;
  }

  const usage = record(raw.usage);
  const status = record(usage.coverage);
  const context = record(raw.context);
  const compaction = record(raw.compaction);
  const latest = record(compaction.latest);
  const before = count(latest.before_tokens);
  const after = count(latest.after_tokens);

  return {
    runId: raw.run_id,
    serverE2eMs: count(raw.server_e2e_ms),
    usage: {
      total: count(usage.total_tokens),
      input: count(usage.input_tokens),
      output: count(usage.output_tokens),
      hit: count(usage.cached_input_tokens),
      miss: count(usage.uncached_input_tokens),
      totalCoverage: coverage(status.total),
      inputCoverage: coverage(status.input),
      outputCoverage: coverage(status.output),
      cacheCoverage: coverage(status.cache),
    },
    context: {
      used: count(context.used_tokens),
      window: count(context.window_tokens),
      estimated: context.count_source === "estimated",
      automatic: context.auto_compaction_enabled === true,
      trigger: count(context.compaction_trigger_tokens),
    },
    compaction: {
      count: count(compaction.applied_count),
      latest:
        before !== null && after !== null && after < before
          ? { before, after }
          : null,
    },
  };
}

export type TurnMetrics = NonNullable<ReturnType<typeof parseTurnMetrics>>;

export function parseTurnMetricsEvent(value: unknown) {
  return parseTurnMetrics(record(value).turn_metrics);
}
