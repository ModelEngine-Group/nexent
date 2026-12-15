// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { Alert, Button, Empty, Select, Spin } from "antd";
import { useId } from "react";
import { useTranslation } from "react-i18next";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type {
  LatencyDay,
  LatencyMetric,
  LatencyResponse,
} from "@/types/latencyMonitoring";
import styles from "../../agentMonitoring.module.css";
import latencyStyles from "./latencyPercentiles.module.css";

const series = [
  {
    key: "p50_ms",
    name: "P50",
    dash: undefined,
    color: "var(--color-chart-1)",
  },
  { key: "p95_ms", name: "P95", dash: "6 4", color: "var(--color-chart-2)" },
  { key: "p99_ms", name: "P99", dash: "2 3", color: "var(--color-chart-3)" },
] as const;
const chartHeight = 250;

export function LatencyPercentiles({
  metric,
  metrics,
  onChange,
  payload,
  loading,
  failed,
  hasRange,
  onRetry,
  onDrilldown,
}: {
  metric: LatencyMetric;
  metrics: readonly LatencyMetric[];
  onChange: (metric: LatencyMetric) => void;
  payload?: LatencyResponse;
  loading: boolean;
  failed: boolean;
  hasRange: boolean;
  onRetry: () => void;
  onDrilldown?: () => void;
}) {
  const { t, i18n } = useTranslation("common");
  const titleId = useId();
  const number = new Intl.NumberFormat(i18n.language, {
    maximumFractionDigits: 2,
  });
  const formatMs = (value?: number | null) =>
    value == null
      ? "—"
      : t("ops.monitoring.latency.milliseconds", {
          value: number.format(value),
        });
  const sampleCount = (day: LatencyDay) =>
    day.has_facts ? number.format(day.sample_count) : "—";
  const rows = payload?.data.days ?? [];
  const observedDates = rows.filter((day) => day.has_facts);
  const summary = payload?.data.summary;
  const showChart = Boolean(summary?.sample_count);
  const emptyText = !hasRange
    ? t("ops.monitoring.chooseRange")
    : observedDates.length
      ? t("ops.monitoring.latency.noSamples")
      : t("ops.monitoring.latency.noFacts");

  return (
    <section
      className={styles.trend}
      aria-labelledby={titleId}
      aria-busy={loading}
      data-chart-palette="default"
    >
      <header className={styles.trendHeader}>
        <h3 id={titleId}>{t("ops.monitoring.latency.title")}</h3>
        {metrics.length > 1 ? (
          <Select
            aria-label={t("ops.monitoring.latency.title")}
            value={metric}
            options={metrics.map((value) => ({
              value,
              label: t(`ops.monitoring.latency.metric.${value}`),
            }))}
            onChange={onChange}
            popupMatchSelectWidth={false}
          />
        ) : (
          <span>{t("ops.monitoring.latency.metric." + metric)}</span>
        )}
      </header>
      {failed ? (
        <div className={styles.chartState} style={{ minHeight: chartHeight }}>
          <Alert
            type="error"
            showIcon
            title={t("ops.loadError")}
            action={
              <Button size="small" onClick={onRetry}>
                {t("common.refresh")}
              </Button>
            }
          />
        </div>
      ) : loading && !summary ? (
        <div className={styles.chartState} style={{ minHeight: chartHeight }}>
          <Spin aria-label={t("common.loading")} />
        </div>
      ) : (
        <>
          <dl className={latencyStyles.values}>
            {series.map(({ key, name }) => (
              <div key={key}>
                <dt>{name}</dt>
                <dd>{formatMs(summary?.[key])}</dd>
              </div>
            ))}
            <div>
              <dt>{t("ops.monitoring.latency.samples")}</dt>
              <dd>
                {observedDates.length && summary
                  ? number.format(summary.sample_count)
                  : "—"}
              </dd>
            </div>
          </dl>
          {showChart ? (
            <div
              className={styles.chart}
              role="group"
              aria-label={t("ops.monitoring.latency.daily")}
            >
              <ResponsiveContainer width="100%" height={chartHeight}>
                <LineChart
                  data={rows}
                  margin={{ top: 12, right: 16, left: 0, bottom: 4 }}
                  accessibilityLayer
                >
                  <CartesianGrid
                    vertical={false}
                    stroke="var(--color-border-separator-subtle)"
                  />
                  <XAxis
                    dataKey="statistic_date"
                    tickFormatter={(day: string) => day.slice(5)}
                    minTickGap={24}
                  />
                  <YAxis tickFormatter={formatMs} />
                  <Tooltip
                    filterNull={false}
                    formatter={(value) =>
                      formatMs(typeof value === "number" ? value : null)
                    }
                    labelFormatter={(label: string) => {
                      const day = rows.find(
                        (row) => row.statistic_date === label
                      );
                      return `${label} · ${t("ops.monitoring.latency.samples")} ${day ? sampleCount(day) : "—"}`;
                    }}
                  />
                  <Legend />
                  {series.map(({ key, name, dash, color }) => (
                    <Line
                      key={key}
                      dataKey={key}
                      name={name}
                      stroke={color}
                      strokeWidth={2}
                      strokeDasharray={dash}
                      connectNulls={false}
                      dot={{ r: 2 }}
                      isAnimationActive={false}
                    />
                  ))}
                </LineChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div
              className={styles.chartState}
              style={{ minHeight: chartHeight }}
            >
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={emptyText}
              />
            </div>
          )}
          {observedDates.length > 0 && observedDates.length < rows.length && (
            <p className={latencyStyles.note}>
              {t("ops.monitoring.latency.available", {
                start: observedDates[0].statistic_date,
                end: observedDates[observedDates.length - 1].statistic_date,
                count: observedDates.length,
              })}
            </p>
          )}
          {rows.length > 0 && (
            <details className={latencyStyles.daily}>
              <summary>{t("ops.monitoring.latency.daily")}</summary>
              <table>
                <thead>
                  <tr>
                    <th scope="col">{t("ops.monitoring.date")}</th>
                    {series.map(({ name }) => (
                      <th scope="col" key={name}>
                        {name}
                      </th>
                    ))}
                    <th scope="col">{t("ops.monitoring.latency.samples")}</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((day) => (
                    <tr key={day.statistic_date}>
                      <th scope="row">{day.statistic_date}</th>
                      {series.map(({ key }) => (
                        <td key={key}>{formatMs(day[key])}</td>
                      ))}
                      <td>{sampleCount(day)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          )}
        </>
      )}
      {onDrilldown && (
        <Button type="link" onClick={onDrilldown}>
          {t("ops.monitoring.latency.drilldown")}
        </Button>
      )}
    </section>
  );
}
