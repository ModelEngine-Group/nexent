// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Alert, Button, Empty, Pagination, Table } from "antd";
import type { TableProps } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { getModelMonitoringList } from "@/services/modelMonitoringService";
import type {
  ModelListRequest,
  ModelListSort,
  ModelMonitoringRow,
  ModelMonitoringSelection,
} from "@/types/modelMonitoring";
import { resourceKey } from "../../useMonitoringDirectories";
import { MonitoringColumnSearch } from "../shared/MonitoringColumnSearch";
import { LatencyListValues } from "../shared/LatencyListColumn";
import {
  formatMonitoringTableNumber,
  formatMonitoringTableRate,
  MonitoringTokenCell,
} from "../shared/monitoringTableValues";
import styles from "../../agentMonitoring.module.css";

const defaultList: ModelListRequest = {
  page: 1,
  pageSize: 10,
  search: "",
  sortBy: "name",
  descending: false,
};

export function ModelMonitoringDetails({
  queryKey,
  scopeLoading,
  hasRange,
  onViewStatistics,
}: {
  queryKey: readonly [string, string, string, ModelMonitoringSelection | null];
  scopeLoading: boolean;
  hasRange: boolean;
  onViewStatistics: (row: ModelMonitoringRow) => void;
}) {
  const { t, i18n } = useTranslation("common");
  const titleId = useId();
  const selection = queryKey[3];
  const scope = JSON.stringify(selection);
  const [list, setList] = useState(defaultList);
  const [listScope, setListScope] = useState(scope);
  if (listScope !== scope) {
    setListScope(scope);
    if (list.page !== 1) setList({ ...list, page: 1 });
  }
  const request = listScope === scope ? list : { ...list, page: 1 };
  const showLatency = !selection?.modelId;
  const requestedLatency = showLatency ? "model_duration" : undefined;
  const details = useQuery({
    queryKey: [...queryKey, "list", request, requestedLatency],
    queryFn: ({ signal }) =>
      getModelMonitoringList(selection!, request, signal, requestedLatency),
    enabled: selection !== null,
    placeholderData: keepPreviousData,
  });
  const firstAnswerDetails = useQuery({
    queryKey: [...queryKey, "list", request, "model_ttft"],
    queryFn: ({ signal }) =>
      getModelMonitoringList(selection!, request, signal, "model_ttft"),
    enabled: selection !== null && showLatency,
    placeholderData: keepPreviousData,
  });
  const firstAnswerRows = firstAnswerDetails.isPlaceholderData
    ? undefined
    : firstAnswerDetails.data?.data.items;
  const firstAnswerLatency = new Map(
    firstAnswerRows?.map((row) => [
      resourceKey(row.tenant_id, row.model_id),
      row.latency_percentiles,
    ])
  );
  const response = details.isPlaceholderData ? undefined : details.data;
  const total = response?.data.total;
  const lastPage = Math.max(1, Math.ceil((total ?? 0) / list.pageSize));
  if (listScope === scope && response && list.page > lastPage) {
    setList({ ...list, page: lastPage });
  }

  const label = (key: string) => t(`ops.monitoring.model.details.${key}`);
  const loading =
    scopeLoading ||
    (selection !== null && (details.isPending || details.isFetching));
  const number = (value: number | null | undefined) =>
    formatMonitoringTableNumber(value, i18n.language);
  const sortColumn = (
    key: ModelListSort,
    title: string,
    width: number
  ): NonNullable<TableProps<ModelMonitoringRow>["columns"]>[number] => ({
    key,
    title,
    width,
    ellipsis: { showTitle: false },
    sorter: true,
    sortDirections: ["ascend", "descend"],
    sortOrder:
      list.sortBy === key ? (list.descending ? "descend" : "ascend") : null,
    align: "right",
  });
  const numericColumns = {
    request_count: { label: "requests", width: 92 },
    error_rate: { label: "errorRate", width: 92 },
    avg_duration_ms: { label: "duration", width: 112 },
    avg_ttft_ms: { label: "firstToken", width: 126 },
    avg_generation_rate: { label: "generationRate", width: 124 },
  } as const;
  const numericColumn = (key: keyof typeof numericColumns) => ({
    ...sortColumn(
      key,
      label(numericColumns[key].label),
      numericColumns[key].width
    ),
    render: (_: unknown, row: ModelMonitoringRow) =>
      key === "error_rate"
        ? formatMonitoringTableRate(row.metrics?.error_rate, i18n.language)
        : number(row.metrics?.[key]),
  });
  const columns: NonNullable<TableProps<ModelMonitoringRow>["columns"]> = [
    {
      title: (
        <span className={styles.displayNameHeader}>
          {label("name")}
          <MonitoringColumnSearch
            search={list.search}
            placeholder={label("search")}
            disabled={!selection}
            onSubmit={(search) =>
              setList((current) =>
                current.search === search && current.page === 1
                  ? current
                  : { ...current, page: 1, search }
              )
            }
          />
        </span>
      ),
      key: "display_name",
      width: 200,
      ellipsis: true,
      render: (_, row) => {
        const name = row.display_name || row.model_name || `#${row.model_id}`;
        return (
          <>
            <span className={styles.displayName} title={name}>
              {name}
            </span>
            {row.display_name && row.model_name && row.model_name !== name && (
              <small
                className={`${styles.rowTenant} ${styles.displayName}`}
                title={row.model_name}
              >
                {row.model_name}
              </small>
            )}
          </>
        );
      },
    },
    {
      title: label("type"),
      key: "model_type",
      width: 98,
      ellipsis: true,
      render: (_, row) =>
        row.model_type
          ? t(`tenantResources.models.type.${row.model_type}`, {
              defaultValue: row.model_type,
            })
          : "—",
    },
    {
      title: label("status"),
      key: "connect_status",
      width: 92,
      ellipsis: true,
      render: (_, row) =>
        row.connect_status
          ? t(`model.status.${row.connect_status}`, {
              defaultValue: row.connect_status,
            })
          : "—",
    },
    {
      title: label("source"),
      dataIndex: "model_factory",
      width: 96,
      ellipsis: true,
      render: (value: string | null) => value || "—",
    },
    numericColumn("request_count"),
    numericColumn("error_rate"),
    numericColumn("avg_duration_ms"),
    ...(showLatency
      ? [
          {
            key: "duration_percentiles",
            width: 230,
            align: "right" as const,
            title: label("durationPercentiles"),
            render: (_: unknown, row: ModelMonitoringRow) => (
              <LatencyListValues values={row.latency_percentiles} />
            ),
          },
        ]
      : []),
    numericColumn("avg_ttft_ms"),
    ...(showLatency
      ? [
          {
            key: "ttft_percentiles",
            width: 230,
            align: "right" as const,
            title: label("firstTokenPercentiles"),
            render: (_: unknown, row: ModelMonitoringRow) => (
              <LatencyListValues
                values={firstAnswerLatency.get(
                  resourceKey(row.tenant_id, row.model_id)
                )}
              />
            ),
          },
        ]
      : []),
    numericColumn("avg_generation_rate"),
    {
      ...sortColumn("total_tokens", label("tokens"), 104),
      render: (_, row) => (
        <MonitoringTokenCell
          className={styles.tokenValue}
          value={row.metrics?.total_tokens?.value}
          language={i18n.language}
        />
      ),
    },
    {
      title: label("action"),
      key: "action",
      width: 126,
      ellipsis: true,
      render: (_, row) => (
        <Button
          type="link"
          size="small"
          disabled={
            selection?.tenantId === row.tenant_id &&
            selection.modelId === row.model_id
          }
          onClick={() => onViewStatistics(row)}
        >
          {label("view")}
        </Button>
      ),
    },
  ];
  const onTableChange: NonNullable<
    TableProps<ModelMonitoringRow>["onChange"]
  > = (_pagination, _filters, sorter, extra) => {
    if (extra.action !== "sort" || Array.isArray(sorter)) return;
    setList((current) => ({
      ...current,
      page: 1,
      sortBy: sorter.order ? (sorter.columnKey as ModelListSort) : "name",
      descending: sorter.order === "descend",
    }));
  };
  return (
    <section
      aria-labelledby={titleId}
      aria-busy={loading}
      className={styles.details}
    >
      <h2 id={titleId} className={styles.detailsHeading}>
        {label("title")}
      </h2>
      {details.isError && (
        <Alert type="error" showIcon title={label("failed")} />
      )}
      <Table<ModelMonitoringRow>
        className={styles.detailsTable}
        tableLayout="fixed"
        columns={columns}
        dataSource={response?.data.items ?? []}
        rowKey={(row) => resourceKey(row.tenant_id, row.model_id)}
        loading={loading}
        pagination={false}
        onChange={onTableChange}
        locale={{
          emptyText:
            loading || details.isError ? null : (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={
                  selection
                    ? label(list.search ? "noMatch" : "empty")
                    : t(
                        hasRange
                          ? "ops.loadError"
                          : "ops.monitoring.chooseRange"
                      )
                }
              />
            ),
        }}
        scroll={{
          x: columns.reduce((width, column) => width + Number(column.width), 0),
        }}
        size="small"
      />
      {total !== undefined && (
        <Pagination
          className={styles.detailsPagination}
          current={Math.min(list.page, lastPage)}
          pageSize={list.pageSize}
          total={total}
          showSizeChanger
          pageSizeOptions={[10, 20, 50, 100]}
          showQuickJumper
          showTotal={(count) =>
            t("ops.monitoring.model.details.total", { total: number(count) })
          }
          onChange={(page, pageSize) =>
            setList((current) => ({
              ...current,
              page: pageSize === current.pageSize ? page : 1,
              pageSize,
            }))
          }
        />
      )}
    </section>
  );
}
