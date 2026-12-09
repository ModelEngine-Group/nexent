// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";

import { useAuiState } from "@assistant-ui/react";
import { Popover, Tooltip, theme } from "antd";
import {
  ChevronDown,
  ClockIcon,
  Database,
  Gauge,
  Layers,
  Minimize2,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import type {
  Coverage,
  TurnMetrics as TurnMetricsData,
} from "@/lib/turnMetrics";

function percent(value: number | null, total: number | null) {
  return value !== null && total !== null && total > 0
    ? Math.round((value / total) * 100)
    : null;
}

function width(value: number) {
  return `${Math.min(100, Math.max(0, value))}%`;
}

function TurnMetricsDetails({ metrics }: { metrics: TurnMetricsData }) {
  const { t, i18n } = useTranslation();
  const { token } = theme.useToken();
  const { usage, context, compaction } = metrics;
  const number = new Intl.NumberFormat(i18n.language);
  const compact = new Intl.NumberFormat(i18n.language, {
    notation: "compact",
    maximumFractionDigits: 1,
  });
  const unknown = t("chat.tokenUsage.unknown");
  const format = (value: number | null) =>
    value === null ? unknown : number.format(value);
  const formatUsage = (value: number | null, coverage: Coverage) =>
    value !== null && coverage === "partial"
      ? t("chat.turnMetrics.reported", { count: format(value) })
      : format(value);
  const cacheRate =
    usage.inputCoverage === "complete" && usage.cacheCoverage === "complete"
      ? percent(usage.hit, usage.input)
      : null;
  const contextRate = percent(context.used, context.window);
  const trigger = context.automatic
    ? percent(context.trigger, context.window)
    : null;
  const split =
    usage.cacheCoverage === "complete" &&
    usage.hit !== null &&
    usage.miss !== null;
  const segments = split
    ? [
        { name: "hit", value: usage.hit, color: token.colorPrimaryBorder },
        { name: "miss", value: usage.miss, color: token.colorPrimary },
        { name: "output", value: usage.output, color: token.colorWarning },
      ]
    : [
        { name: "input", value: usage.input, color: token.colorPrimary },
        { name: "output", value: usage.output, color: token.colorWarning },
      ];
  const bar =
    usage.totalCoverage === "complete" &&
    usage.total !== null &&
    usage.total > 0 &&
    usage.inputCoverage === "complete" &&
    usage.outputCoverage === "complete";
  const history = compaction.latest;
  const content = (
    <div className="w-72 max-w-[75vw] space-y-3 text-xs">
      <section className="space-y-2">
        <div className="flex justify-between gap-3">
          <span className="flex items-center gap-1.5 font-medium">
            <Layers size={14} />
            {t("chat.turnMetrics.total")}
          </span>
          <strong className="text-right tabular-nums">
            {formatUsage(usage.total, usage.totalCoverage)}
          </strong>
        </div>
        <div className="flex justify-between text-muted-foreground">
          <span>{t("chat.turnMetrics.cacheRate")}</span>
          <span>{cacheRate === null ? unknown : `${cacheRate}%`}</span>
        </div>
        {bar && (
          <div
            className="flex h-1.5 overflow-hidden rounded-full bg-muted"
            aria-hidden
          >
            {segments.map(({ name, value, color }) => (
              <div
                key={name}
                style={{
                  width: width((100 * (value ?? 0)) / (usage.total ?? 1)),
                  backgroundColor: color,
                }}
              />
            ))}
          </div>
        )}
        <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 [&>dd]:text-right [&>dd]:tabular-nums">
          {split ? (
            <>
              <dt>{t("chat.turnMetrics.inputHit")}</dt>
              <dd>{format(usage.hit)}</dd>
              <dt>{t("chat.turnMetrics.inputMiss")}</dt>
              <dd>{format(usage.miss)}</dd>
            </>
          ) : (
            <>
              <dt>{t("chat.tokenUsage.input")}</dt>
              <dd>{formatUsage(usage.input, usage.inputCoverage)}</dd>
            </>
          )}
          <dt>{t("chat.tokenUsage.output")}</dt>
          <dd>{formatUsage(usage.output, usage.outputCoverage)}</dd>
        </dl>
      </section>
      <section className="space-y-2 border-t border-border pt-3">
        <div className="flex items-center gap-1.5 font-medium">
          <Gauge size={14} />
          {t("chat.turnMetrics.context")}
        </div>
        <div className="flex justify-between">
          <span>{t("chat.turnMetrics.contextUsed")}</span>
          <span>{contextRate === null ? unknown : `${contextRate}%`}</span>
        </div>
        {contextRate !== null && (
          <div className="relative h-1.5 rounded-full bg-muted" aria-hidden>
            <div
              className="h-full rounded-full"
              style={{
                width: width(contextRate),
                backgroundColor: token.colorPrimary,
              }}
            />
            {trigger !== null && (
              <span
                className="absolute -top-0.5 h-2.5 border-l border-muted-foreground"
                style={{ left: width(trigger) }}
              />
            )}
          </div>
        )}
        <div className="flex flex-wrap justify-between gap-x-2 text-muted-foreground">
          <span>
            {context.used === null
              ? unknown
              : context.estimated
                ? t("chat.turnMetrics.estimated", {
                    count: compact.format(context.used),
                  })
                : compact.format(context.used)}{" "}
            /{" "}
            {context.window === null ? unknown : compact.format(context.window)}{" "}
            tokens
          </span>
          {trigger !== null && (
            <span>
              {t("chat.turnMetrics.autoCompaction", { percent: trigger })}
            </span>
          )}
        </div>
        {history && (
          <div
            className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md bg-muted p-2"
            data-testid="turn-compaction"
          >
            <Minimize2 size={13} />
            <span className="mr-auto">
              {t("chat.turnMetrics.compacted")}
              {compaction.count !== null &&
                compaction.count > 1 &&
                ` · ${t("chat.turnMetrics.compactions", { count: compaction.count })}`}
            </span>
            <span>
              {t("chat.turnMetrics.estimated", {
                count: compact.format(history.before),
              })}{" "}
              → {compact.format(history.after)}
            </span>
            <strong style={{ color: token.colorPrimary }}>
              −{percent(history.before - history.after, history.before)}%
            </strong>
          </div>
        )}
      </section>
    </div>
  );

  return (
    <>
      {metrics.serverE2eMs !== null && (
        <Tooltip title={t("chat.turnMetrics.serverE2e")}>
          <span
            className="inline-flex items-center gap-1 text-xs text-muted-foreground"
            aria-label={t("chat.turnMetrics.serverE2e")}
            data-testid="turn-server-time"
          >
            <ClockIcon size={12} />
            {metrics.serverE2eMs < 1000
              ? `${metrics.serverE2eMs}ms`
              : `${(metrics.serverE2eMs / 1000).toFixed(2)}s`}
          </span>
        </Tooltip>
      )}
      <Popover content={content} trigger="click" placement="bottomRight">
        <button
          type="button"
          className="inline-flex items-center gap-1.5 rounded-md bg-transparent px-2 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
          data-testid="turn-metrics"
        >
          <Database size={12} />
          {t("chat.turnMetrics.cacheLabel", {
            value: cacheRate === null ? unknown : `${cacheRate}%`,
          })}
          <Gauge size={12} />
          {t("chat.turnMetrics.contextLabel", {
            value: contextRate === null ? unknown : `${contextRate}%`,
          })}
          <ChevronDown size={12} />
        </button>
      </Popover>
    </>
  );
}

export function TurnMetrics() {
  const metrics = useAuiState(
    (state) =>
      state.message.metadata?.custom?.turnMetrics as TurnMetricsData | undefined
  );
  return metrics ? <TurnMetricsDetails metrics={metrics} /> : null;
}
