// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Empty, Pagination, Table } from "antd";
import type { TableProps } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { getMcpMonitoringList } from "@/services/mcpMonitoringService";
import type {
  McpMonitoringDimension,
  McpMonitoringListOptions,
  McpMonitoringQueryKey,
  McpMonitoringRow,
  McpMonitoringSort,
} from "@/types/mcpMonitoring";
import styles from "../../agentMonitoring.module.css";
import { MonitoringColumnSearch } from "../shared/MonitoringColumnSearch";
import { LatencyListValues } from "../shared/LatencyListColumn";
import {
  getMcpDrilldownService,
  mcpRowKey,
  mcpRowName,
} from "./mcpMonitoringValues";

const initialList: McpMonitoringListOptions = {
  page: 1,
  pageSize: 10,
  search: "",
  sortBy: "name",
  descending: false,
};

export function McpMonitoringDetails({
  queryKey,
  dimension,
  singleTool,
  scopeLoading,
  hasRange,
  onViewStatistics,
}: {
  queryKey: McpMonitoringQueryKey;
  dimension: McpMonitoringDimension;
  singleTool: boolean;
  scopeLoading: boolean;
  hasRange: boolean;
  onViewStatistics: (row: McpMonitoringRow) => void;
}) {
  const { t, i18n } = useTranslation("common");
  const titleId = useId();
  const selection = queryKey[3];
  const scope = JSON.stringify(selection);
  const [list, setList] = useState(initialList);
  const [listScope, setListScope] = useState(scope);
  if (listScope !== scope) {
    setListScope(scope);
    if (list.page !== 1) setList({ ...list, page: 1 });
  }
  const request = listScope === scope ? list : { ...list, page: 1 };
  const requestedLatency =
    dimension === "services" ? "mcp_duration" : undefined;
  const details = useQuery({
    queryKey: [...queryKey, "list", dimension, request, requestedLatency],
    queryFn: ({ signal }) =>
      getMcpMonitoringList(
        selection!,
        dimension,
        request,
        signal,
        requestedLatency
      ),
    enabled: selection !== null,
  });
  const response = details.isError ? undefined : details.data;
  const uncovered = response?.coverage_state === "uncovered";
  const total =
    uncovered && !response?.data.total ? undefined : response?.data.total;
  const lastPage = Math.max(1, Math.ceil((total ?? 0) / list.pageSize));
  if (listScope === scope && total !== undefined && list.page > lastPage) {
    setList({ ...list, page: lastPage });
  }
  const loading =
    scopeLoading ||
    (selection !== null && (details.isPending || details.isFetching));
  const services = dimension === "services";
  const label = (key: string) => t(`ops.monitoring.mcp.${key}`);
  const number = new Intl.NumberFormat(i18n.language);
  const duration = new Intl.NumberFormat(i18n.language, {
    maximumFractionDigits: 2,
  });
  const format = (value: number | null | undefined) =>
    value == null ? "—" : number.format(value);
  const sortableMetric = (
    key: Exclude<McpMonitoringSort, "name">,
    title: string,
    width: number
  ): NonNullable<TableProps<McpMonitoringRow>["columns"]>[number] => ({
    title,
    key,
    width,
    align: "right",
    ellipsis: { showTitle: false },
    sorter: true,
    sortDirections: ["ascend", "descend"],
    sortOrder:
      list.sortBy === key ? (list.descending ? "descend" : "ascend") : null,
    render: (_, row) => {
      const value = row.metrics[key];
      return value == null
        ? "—"
        : (key === "avg_duration_ms" ? duration : number).format(value);
    },
  });
  const columns: NonNullable<TableProps<McpMonitoringRow>["columns"]> = [
    {
      title: (
        <span className={styles.displayNameHeader}>
          {label(services ? "serviceName" : "toolName")}
          <MonitoringColumnSearch
            search={list.search}
            placeholder={label(services ? "searchServices" : "searchTools")}
            disabled={!selection}
            onSubmit={(search) =>
              setList((current) => ({ ...current, page: 1, search }))
            }
          />
        </span>
      ),
      key: "name",
      width: 230,
      ellipsis: true,
      render: (_, row) => {
        const name = mcpRowName(row);
        return (
          <span className={styles.displayName} title={name}>
            {name}
          </span>
        );
      },
    },
  ];
  if (services)
    columns.push(
      {
        title: t("common.source"),
        key: "source",
        width: 182,
        ellipsis: true,
        render: (_, row) =>
          row.mcp_server_type && row.mcp_server_type !== "unknown"
            ? label(`source.${row.mcp_server_type}`)
            : "—",
      },
      {
        title: label("activeTools"),
        key: "active_tools",
        width: 138,
        align: "right",
        ellipsis: true,
        render: (_, row) => format(row.active_tools),
      }
    );
  columns.push(
    sortableMetric("request_count", label("calls"), 116),
    sortableMetric("avg_duration_ms", label("latency"), 165)
  );
  if (services)
    columns.push({
      key: "latency_percentiles",
      width: 250,
      align: "right",
      title: t("ops.monitoring.latency.listColumn"),
      render: (_, row) => (
        <LatencyListValues values={row.latency_percentiles} />
      ),
    });
  if (!singleTool)
    columns.push({
      title: t("common.actions"),
      key: "actions",
      width: 132,
      ellipsis: true,
      render: (_, row) =>
        getMcpDrilldownService(row) ? (
          <Button
            type="link"
            size="small"
            onClick={() => onViewStatistics(row)}
          >
            {label("view")}
          </Button>
        ) : (
          "—"
        ),
    });

  const onTableChange: NonNullable<TableProps<McpMonitoringRow>["onChange"]> = (
    _,
    _filters,
    sorter,
    extra
  ) => {
    if (extra.action !== "sort" || Array.isArray(sorter)) return;
    const sortBy = sorter.order ? sorter.columnKey : "name";
    if (
      sortBy === "name" ||
      sortBy === "request_count" ||
      sortBy === "avg_duration_ms"
    ) {
      setList((current) => ({
        ...current,
        page: 1,
        sortBy,
        descending: sorter.order === "descend",
      }));
    }
  };
  const emptyLabel = !hasRange
    ? t("ops.monitoring.chooseRange")
    : uncovered
      ? label("noPublishedStatistics")
      : t("ops.empty");

  return (
    <section
      aria-labelledby={titleId}
      aria-busy={loading}
      className={styles.details}
    >
      <h2 id={titleId} className={styles.detailsHeading}>
        {label(services ? "serviceDetails" : "toolDetails")}
      </h2>
      {details.isError && (
        <Alert type="error" title={t("ops.loadError")} showIcon />
      )}
      <Table<McpMonitoringRow>
        tableLayout="fixed"
        columns={columns}
        scroll={{
          x: columns.reduce((width, column) => width + Number(column.width), 0),
        }}
        dataSource={response?.data.items ?? []}
        rowKey={mcpRowKey}
        loading={loading}
        pagination={false}
        onChange={onTableChange}
        locale={{
          emptyText:
            loading || details.isError ? null : (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={emptyLabel}
              />
            ),
        }}
        size="small"
      />
      {!singleTool && total !== undefined && (
        <Pagination
          className={styles.detailsPagination}
          current={Math.min(list.page, lastPage)}
          pageSize={list.pageSize}
          total={total}
          showSizeChanger
          pageSizeOptions={[10, 20, 50, 100]}
          showQuickJumper
          showTotal={(count) =>
            t(
              services
                ? "ops.monitoring.mcp.totalServices"
                : "ops.monitoring.mcp.totalTools",
              { total: number.format(count) }
            )
          }
          onChange={(page, pageSize) =>
            setList((current) => ({
              ...current,
              page: current.pageSize === pageSize ? page : 1,
              pageSize,
            }))
          }
        />
      )}
    </section>
  );
}
