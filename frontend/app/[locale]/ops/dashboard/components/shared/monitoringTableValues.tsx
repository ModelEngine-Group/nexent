// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { formatCompactMonitoringTokens } from "./formatMonitoringTokens";

export function formatMonitoringTableNumber(
  value: number | null | undefined,
  language: string
) {
  return value == null
    ? "—"
    : new Intl.NumberFormat(language, { maximumFractionDigits: 2 }).format(
        value
      );
}

export function formatMonitoringTableRate(
  value: number | null | undefined,
  language: string
) {
  if (value == null) return "—";
  const formatter = new Intl.NumberFormat(language, {
    style: "percent",
    maximumFractionDigits: 2,
  });
  return value > 0 && value < 0.0001
    ? `<${formatter.format(0.0001)}`
    : formatter.format(value);
}

export function MonitoringTokenCell({
  value,
  language,
  className,
}: {
  value: string | null | undefined;
  language: string;
  className: string;
}) {
  if (value == null) return <span className={className}>—</span>;
  const count = BigInt(value);
  const full = new Intl.NumberFormat(language).format(count);
  if (count < BigInt(10_000)) return <span className={className}>{full}</span>;
  return (
    <span className={className} title={full}>
      {formatCompactMonitoringTokens(value, language)}
    </span>
  );
}
