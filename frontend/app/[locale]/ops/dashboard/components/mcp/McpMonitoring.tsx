// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { useQuery } from "@tanstack/react-query";
import { Alert } from "antd";
import { Activity, Layers, Puzzle } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  getMcpMonitoringSummary,
  getMcpMonitoringTrends,
} from "@/services/mcpMonitoringService";
import type {
  McpMonitoringQueryKey,
  McpMonitoringRow,
} from "@/types/mcpMonitoring";
import { OverviewTrend } from "../overview/OverviewTrend";
import { UnavailableMonitoring } from "../shared/UnavailableMonitoring";
import { McpMonitoringDetails } from "./McpMonitoringDetails";
import { McpMonitoringRankings } from "./McpMonitoringRankings";

export function McpMonitoring({
  additionalMetrics,
  scope,
  queryKey,
  registeredServices,
  viewKey,
  onViewStatistics,
  scopeLoading,
  hasRange,
}: {
  additionalMetrics?: ReactNode;
  scope: "all" | "service" | "tool";
  queryKey: McpMonitoringQueryKey;
  registeredServices: { count: number | null; loading: boolean };
  viewKey: string;
  onViewStatistics: (row: McpMonitoringRow) => void;
  scopeLoading: boolean;
  hasRange: boolean;
}) {
  const { t, i18n } = useTranslation("common");
  const allServices = scope === "all";
  const singleTool = scope === "tool";
  const calls = t("ops.monitoring.mcp.calls");
  const trendTitle = t("ops.monitoring.mcp.trend");
  const dimension = allServices ? "services" : "tools";
  const rankingTitle = t(
    allServices ? "ops.monitoring.mcp.serviceTop" : "ops.monitoring.mcp.toolTop"
  );
  const selection = queryKey[3];
  const summary = useQuery({
    queryKey: [...queryKey, "summary"],
    queryFn: ({ signal }) => getMcpMonitoringSummary(selection!, signal),
    enabled: selection !== null,
  });
  const trends = useQuery({
    queryKey: [...queryKey, "trends"],
    queryFn: ({ signal }) => getMcpMonitoringTrends(selection!, signal),
    enabled: selection !== null,
  });
  const summaryLoading =
    scopeLoading || (selection !== null && summary.isPending);
  const summaryData = summary.isError ? undefined : summary.data?.data;
  const published =
    summary.data?.coverage_state === "uncovered" ? undefined : summaryData;
  const points = trends.data?.data.map((day) => ({
    date: day.statistic_date,
    value: day.request_count,
  }));
  const number = new Intl.NumberFormat(i18n.language);
  const format = (value: number | null, loading: boolean) =>
    loading ? t("common.loading") : value === null ? "—" : number.format(value);
  return (
    <UnavailableMonitoring
      additionalMetrics={additionalMetrics}
      summaryLabel={t("ops.monitoring.mcp.summary")}
      summaryBusy={
        summaryLoading || summary.isFetching || registeredServices.loading
      }
      summaryNotice={
        summary.isError && (
          <Alert type="error" title={t("ops.loadError")} showIcon />
        )
      }
      cards={[
        ...(!singleTool
          ? [
              {
                title: t(
                  allServices
                    ? "ops.monitoring.mcp.currentServices"
                    : "ops.monitoring.mcp.currentTools"
                ),
                Icon: allServices ? Puzzle : Layers,
                value: allServices
                  ? format(registeredServices.count, registeredServices.loading)
                  : format(summaryData?.tool_count ?? null, summaryLoading),
              },
            ]
          : []),
        {
          title: calls,
          Icon: Activity,
          value: format(published?.request_count ?? null, summaryLoading),
          unit:
            published?.request_count != null && !summaryLoading
              ? t("ops.monitoring.mcp.callUnit")
              : undefined,
        },
      ]}
      trendTitle={trendTitle}
      trendPanel={
        <OverviewTrend
          title={trendTitle}
          description={t("ops.monitoring.agent.daily")}
          emptyDescription={
            trends.data?.coverage_state === "uncovered" ||
            (points?.length && points.every(({ value }) => value === null))
              ? "—"
              : undefined
          }
          trend={{
            points,
            publication: trends.data,
            loading:
              scopeLoading ||
              (selection !== null && (trends.isPending || trends.isFetching)),
            failed: trends.isError,
            hasRange,
          }}
        />
      }
      rankingTitle={singleTool ? undefined : rankingTitle}
      rankingPanel={
        !singleTool && (
          <McpMonitoringRankings
            title={rankingTitle}
            queryKey={queryKey}
            dimension={dimension}
            scopeLoading={scopeLoading}
            hasRange={hasRange}
            onViewStatistics={onViewStatistics}
          />
        )
      }
      detailsPanel={
        <McpMonitoringDetails
          key={viewKey}
          queryKey={queryKey}
          dimension={dimension}
          singleTool={singleTool}
          scopeLoading={scopeLoading}
          hasRange={hasRange}
          onViewStatistics={onViewStatistics}
        />
      }
    />
  );
}
