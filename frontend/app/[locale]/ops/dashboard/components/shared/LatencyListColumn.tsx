// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { Flex, Select } from "antd";
import { useTranslation } from "react-i18next";
import type { LatencyMetric, LatencyValues } from "@/types/latencyMonitoring";
import styles from "../../agentMonitoring.module.css";
import { formatMonitoringTableNumber } from "./monitoringTableValues";

export function LatencyListHeading({
  metric,
  metrics,
  onChange,
}: {
  metric: LatencyMetric;
  metrics: readonly LatencyMetric[];
  onChange: (metric: LatencyMetric) => void;
}) {
  const { t } = useTranslation("common");

  return (
    <Flex vertical gap={4}>
      <span>{t("ops.monitoring.latency.listColumn")}</span>
      <Select<LatencyMetric>
        size="small"
        aria-label={t("ops.monitoring.latency.listMetric")}
        value={metric}
        options={metrics.map((value) => ({
          value,
          label: t(`ops.monitoring.latency.metric.${value}`),
        }))}
        onChange={onChange}
      />
    </Flex>
  );
}

export function LatencyListValues({ values }: { values?: LatencyValues | null }) {
  const { t, i18n } = useTranslation("common");
  if (!values?.sample_count) return "—";

  const labels = ([50, 95, 99] as const).map((percentile) => {
    const value = formatMonitoringTableNumber(values[`p${percentile}_ms`], i18n.language);
    return { percentile, label: `P${percentile} ${value}` };
  });
  const samples = t("ops.monitoring.latency.listSamples", { count: values.sample_count });

  return (
    <span
      className={styles.latencyListValues}
      title={[...labels.map(({ label }) => label), samples].join(" · ")}
    >
      {labels.map(({ percentile, label }) => <span key={percentile}>{label}</span>)}
    </span>
  );
}
