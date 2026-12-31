// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { Alert, Button, Flex, Skeleton } from "antd";
import { useId } from "react";
import { useTranslation } from "react-i18next";
import type { CompactionSummary } from "@/types/compactionMonitoring";
import styles from "../../agentMonitoring.module.css";

export function CompactionSummaryPanel({
  summary,
  loading,
  failed,
  hasRange,
  onRetry,
  onDrilldown,
}: {
  summary?: CompactionSummary;
  loading: boolean;
  failed: boolean;
  hasRange: boolean;
  onRetry: () => void;
  onDrilldown?: () => void;
}) {
  const { t, i18n } = useTranslation("common");
  const id = useId();
  const values = summary?.data;
  const dates = values?.sample_dates ?? [];
  const integer = new Intl.NumberFormat(i18n.language);
  const percent = new Intl.NumberFormat(i18n.language, {
    style: "percent",
    maximumFractionDigits: 2,
  });
  const rate = values?.compressed_turn_rate;
  const applied = values?.applied_count;
  const saved = values?.token_savings_amount;
  const savings = values?.token_savings_rate;

  return (
    <section className={styles.trend} aria-labelledby={id} aria-busy={loading}>
      <header className={styles.trendHeader}>
        <h3 id={id}>{t("ops.monitoring.compaction.title")}</h3>
        {onDrilldown && (
          <Button type="link" onClick={onDrilldown}>
            {t("ops.monitoring.compaction.drilldown")}
          </Button>
        )}
      </header>
      {failed ? (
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
      ) : loading && !values ? (
        <Skeleton active title={false} paragraph={{ rows: 3 }} />
      ) : (
        <Flex vertical gap={8}>
          <dl className={styles.cards}>
            <div className={styles.card}>
              <div>
                <dt>{t("ops.monitoring.compaction.rate")}</dt>
                <dd>
                  <strong>{rate == null ? "—" : percent.format(rate)}</strong>
                </dd>
                {values?.compressed_turn_count != null && (
                  <small>
                    {t("ops.monitoring.compaction.counts", {
                      compressed: integer.format(values.compressed_turn_count),
                      known: integer.format(values.known_turn_count),
                    })}
                  </small>
                )}
              </div>
            </div>
            <div className={styles.card}>
              <div>
                <dt>{t("ops.monitoring.compaction.applied")}</dt>
                <dd>
                  <strong>
                    {applied == null ? "—" : integer.format(applied)}
                  </strong>
                </dd>
              </div>
            </div>
            <div className={styles.card}>
              <div>
                <dt title={t("ops.monitoring.compaction.savingsAmountHelp")}>
                  {t("ops.monitoring.compaction.savingsAmount")}
                </dt>
                <dd>
                  <strong>{saved == null ? "—" : integer.format(BigInt(saved))}</strong>
                </dd>
              </div>
            </div>
            <div className={styles.card}>
              <div>
                <dt>{t("ops.monitoring.compaction.savings")}</dt>
                <dd>
                  <strong>
                    {savings == null ? "—" : percent.format(savings)}
                  </strong>
                </dd>
                {values && (
                  <small>
                    {t("ops.monitoring.compaction.savingsSamples", {
                      count: values.savings_sample_count ?? 0,
                    })}
                  </small>
                )}
              </div>
            </div>
          </dl>
          {!hasRange ? (
            <p className={styles.publication}>
              {t("ops.monitoring.chooseRange")}
            </p>
          ) : rate == null ? (
            <p className={styles.publication}>
              {t("ops.monitoring.compaction.noSamples")}
            </p>
          ) : summary?.coverage_state === "partial" && dates.length > 0 ? (
            <p className={styles.publication}>
              {t("ops.monitoring.compaction.coverage", {
                start: dates[0],
                end: dates[dates.length - 1],
                count: dates.length,
              })}
            </p>
          ) : null}
          {summary?.is_stale && (
            <p className={styles.publication}>
              {t("ops.monitoring.compaction.stale")}
            </p>
          )}
        </Flex>
      )}
    </section>
  );
}
