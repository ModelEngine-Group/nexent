// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useTranslation } from "react-i18next";
import { formatMetric } from "@/lib/trajectory";
import { nodeDuration } from "./TrajectoryPresentation";
import type {
  Percentiles,
  TrajectorySummary as Summary,
} from "@/types/trajectory";

export function TrajectorySummary({
  summary,
  pending = false,
}: {
  summary?: Summary;
  pending?: boolean;
}) {
  const { t } = useTranslation();
  const valid = summary?.complete ? summary : undefined;
  const samples = (count?: number) =>
    count === undefined
      ? t("trajectory.samplesUnknown")
      : t("trajectory.samples", { count });
  const percentiles = (values?: Percentiles, adaptiveUnits = false) => (
    <div className="trajectory-percentiles">
      {(["p50_ms", "p90_ms", "p99_ms"] as const).map((key) => (
        <div key={key}>
          <small>{key.slice(0, 3).toUpperCase()}</small>
          <strong>
            {adaptiveUnits
              ? nodeDuration(values?.[key])
              : `${formatMetric(values?.[key] == null ? null : values[key] / 1000)} s`}
          </strong>
        </div>
      ))}
    </div>
  );
  return (
    <>
      <div
        className="mb-2 flex min-h-4 shrink-0 flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--color-text-secondary)]"
        role="status"
        aria-busy={pending}
      >
        {summary?.scope_type && (
          <span>
            {t(
              summary.scope_type === "filtered"
                ? "trajectory.statisticsFiltered"
                : summary.scope_type === "global"
                  ? "trajectory.statisticsGlobal"
                  : "trajectory.statisticsTenant"
            )}
          </span>
        )}
        {(pending || summary?.scope_type) && (
          <span>
            {!pending && summary?.computed_at
              ? t("trajectory.statisticsComputedAt", {
                  time: new Date(summary.computed_at).toLocaleString(),
                })
              : t("trajectory.statisticsPreparing")}
          </span>
        )}
        {summary?.coverage?.reasons?.includes("ttft_projection_pending") && (
          <span>{t("trajectory.statisticsTtftPreparing")}</span>
        )}
      </div>
      <div className="trajectory-summary">
        <section style={{ borderLeftColor: "#0067D1", color: "#0067D1" }}>
          <header>{t("trajectory.conversationCount")}</header>
          <strong>{formatMetric(valid?.conversation_count, 0)}</strong>
        </section>
        <section style={{ borderLeftColor: "#AD6800", color: "#AD6800" }}>
          <header>
            {t("trajectory.meanDuration")}
            <small>{samples(valid?.duration.sample_count)}</small>
          </header>
          <strong>
            <span>
              {formatMetric(
                valid?.duration.mean_ms == null
                  ? null
                  : valid.duration.mean_ms / 1000
              )}
            </span>{" "}
            s
          </strong>
        </section>
        <section style={{ borderLeftColor: "#722ED1", color: "#722ED1" }}>
          <header>
            {t("trajectory.ttft")}
            <small>{samples(valid?.ttft.sample_count)}</small>
          </header>
          {percentiles(valid?.ttft, true)}
        </section>
        <section style={{ borderLeftColor: "#08979C", color: "#08979C" }}>
          <header title={t("trajectory.runDurationHint")}>
            {t("trajectory.runDuration")}
            <small>{samples(valid?.duration.sample_count)}</small>
          </header>
          {percentiles(valid?.duration)}
        </section>
      </div>
    </>
  );
}
