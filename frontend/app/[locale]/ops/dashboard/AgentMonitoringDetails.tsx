// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import {
  keepPreviousData,
  queryOptions,
  useQueries,
  useQuery,
} from "@tanstack/react-query";
import { Alert, Button, Empty, Pagination, Table, Tooltip } from "antd";
import type { TableProps } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  getAgentMonitoringList,
  getAgentMonitoringStatuses,
} from "@/services/agentMonitoringService";
import type {
  AgentListRequest,
  AgentListSort,
  AgentMonitoringRow,
  AgentMonitoringStatus,
} from "@/types/agentMonitoring";
import type { OperationsResource } from "@/types/operations";
import { getAgentSuccessRate } from "./agentMonitoringValues";
import {
  formatMonitoringTableNumber,
  formatMonitoringTableRate,
  MonitoringTokenCell,
} from "./components/shared/monitoringTableValues";
import {
  agentMonitoringStatusKey,
  type useAgentMonitoring,
} from "./useAgentMonitoring";
import { resourceKey } from "./useMonitoringDirectories";
import { MonitoringColumnSearch } from "./components/shared/MonitoringColumnSearch";
import { LatencyListValues } from "./components/shared/LatencyListColumn";
import styles from "./agentMonitoring.module.css";

const defaultList: AgentListRequest = {
  page: 1,
  pageSize: 10,
  search: "",
  sortBy: "name",
  descending: false,
};

export function AgentMonitoringDetails({
  queryKey,
  scopeLoading,
  hasRange,
  selectedResource,
  inventory,
  canReadInventory,
  canViewStatistics,
  onViewStatistics,
}: {
  queryKey: ReturnType<typeof useAgentMonitoring>["queryKey"];
  scopeLoading: boolean;
  hasRange: boolean;
  selectedResource: string;
  inventory: OperationsResource[] | undefined;
  canReadInventory: boolean;
  canViewStatistics: (key: string) => boolean;
  onViewStatistics: (key: string) => void;
}) {
  const { t, i18n } = useTranslation("common");
  const titleId = useId();
  const [list, setList] = useState(defaultList);
  const selection = queryKey[3];
  const scope = JSON.stringify(selection);
  const [listScope, setListScope] = useState(scope);
  if (listScope !== scope) {
    setListScope(scope);
    if (list.page !== 1) setList({ ...list, page: 1 });
  }
  const request = listScope === scope ? list : { ...list, page: 1 };
  const showLatency = !selectedResource;
  const requestedLatency = showLatency ? "agent_duration" : undefined;
  const details = useQuery({
    queryKey: [...queryKey, "list", request, requestedLatency],
    queryFn: ({ signal }) =>
      getAgentMonitoringList(selection!, request, signal, requestedLatency),
    enabled: selection !== null,
    placeholderData: keepPreviousData,
  });
  const firstAnswerDetails = useQuery({
    queryKey: [...queryKey, "list", request, "agent_ttft"],
    queryFn: ({ signal }) =>
      getAgentMonitoringList(selection!, request, signal, "agent_ttft"),
    enabled: selection !== null && showLatency,
    placeholderData: keepPreviousData,
  });
  const firstAnswerRows = firstAnswerDetails.isPlaceholderData
    ? undefined
    : firstAnswerDetails.data?.data.items;
  const firstAnswerLatency = new Map(
    firstAnswerRows?.map((row) => [
      resourceKey(row.tenant_id, row.agent_id),
      row.latency_percentiles,
    ])
  );
  const response = details.isPlaceholderData ? undefined : details.data;
  const statusTenants = canReadInventory
    ? Array.from(
        new Set(
          response?.data.items
            .filter((row) => row.is_current && !row.agent_deleted)
            .map((row) => row.tenant_id)
        )
      )
    : [];
  const availabilityQueries = useQueries({
    queries: statusTenants.map((tenantId) =>
      queryOptions({
        queryKey: [
          ...agentMonitoringStatusKey(queryKey[1], queryKey[2]),
          tenantId,
        ],
        queryFn: ({ signal }) => getAgentMonitoringStatuses(tenantId, signal),
        staleTime: Infinity,
        retry: false,
      })
    ),
  });
  const statusByAgent = new Map<string, AgentMonitoringStatus>();
  statusTenants.forEach((tenantId, index) => {
    const lookup = availabilityQueries[index];
    if (!lookup.isSuccess) return;
    for (const agent of lookup.data) {
      statusByAgent.set(resourceKey(tenantId, agent.agent_id), agent);
    }
  });
  const total = response?.data.total;
  const lastPage = Math.max(1, Math.ceil((total ?? 0) / list.pageSize));
  if (listScope === scope && response && list.page > lastPage) {
    setList({ ...list, page: lastPage });
  }

  const label = (key: string) => t(`ops.monitoring.agent.details.${key}`);
  const loading = scopeLoading || (selection !== null && details.isPending);
  const number = (value: number | null | undefined) =>
    formatMonitoringTableNumber(value, i18n.language);
  const modelNames = new Map(
    inventory
      ?.filter((item) => item.kind === "model")
      .map((item) => [resourceKey(item.tenant_id, item.id), item.name])
  );
  const sortColumn = (
    key: AgentListSort,
    title: string,
    width: number
  ): NonNullable<TableProps<AgentMonitoringRow>["columns"]>[number] => ({
    key,
    title,
    width,
    ellipsis: { showTitle: false },
    sorter: true,
    sortDirections: ["ascend", "descend"],
    sortOrder:
      list.sortBy === key ? (list.descending ? "descend" : "ascend") : null,
    align: "right" as const,
  });
  const columns: NonNullable<TableProps<AgentMonitoringRow>["columns"]> = [
    {
      title: (
        <span className={styles.displayNameHeader}>
          {label("displayName")}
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
      width: 188,
      ellipsis: true,
      render: (_, row) => {
        const name =
          row.display_name ||
          row.name ||
          t("ops.monitoring.agent.details.agentId", { id: row.agent_id });
        const label = row.agent_deleted
          ? `${name}${t("common.deletedAgentSuffix")}`
          : name;
        return (
          <span className={styles.displayName} title={label}>
            {label}
          </span>
        );
      },
    },
    {
      title: label("name"),
      dataIndex: "name",
      width: 138,
      ellipsis: true,
      render: (name: AgentMonitoringRow["name"]) => name || "—",
    },
    {
      title: label("model"),
      key: "model",
      width: 160,
      ellipsis: true,
      render: (_, row) => {
        const names = row.model_ids?.map((id) =>
          modelNames.get(resourceKey(row.tenant_id, id))
        );
        return names?.some(Boolean) ? (
          names
            .map((name) => name || "—")
            .join(t("ops.monitoring.agent.details.modelSeparator"))
        ) : (
          <span title={label("modelMissing")}>—</span>
        );
      },
    },
    {
      title: label("status"),
      key: "status",
      width: 76,
      ellipsis: true,
      render: (_, row) => {
        if (row.agent_deleted) return label("statusDeleted");
        if (!row.is_current)
          return <span title={label("statusMissing")}>—</span>;
        const status = statusByAgent.get(
          resourceKey(row.tenant_id, row.agent_id)
        );
        if (status?.enabled === false) return label("statusDisabled");
        if (row.current_version_no === undefined) {
          return <span title={label("statusMissing")}>—</span>;
        }
        if (row.current_version_no === null) return label("statusUnpublished");
        const available = status?.is_available;
        if (available == null) {
          return <span title={label("statusMissing")}>—</span>;
        }
        return t(
          available
            ? "mcpConfig.status.available"
            : "mcpConfig.status.unavailable"
        );
      },
    },
    {
      ...sortColumn("execution_count", t("ops.monitoring.agent.execution"), 88),
      render: (_, row) => number(row.metrics?.execution_count),
    },
    {
      ...sortColumn("total_tokens", t("ops.monitoring.agent.tokenCard"), 108),
      render: (_, row) => (
        <MonitoringTokenCell
          className={styles.tokenValue}
          value={row.tokens?.total_tokens?.value}
          language={i18n.language}
        />
      ),
    },
    {
      ...sortColumn("avg_duration_ms", label("duration"), 124),
      render: (_, row) => number(row.metrics?.avg_duration_ms),
    },
    ...(showLatency
      ? [
          {
            key: "duration_percentiles",
            width: 230,
            align: "right" as const,
            title: label("durationPercentiles"),
            render: (_: unknown, row: AgentMonitoringRow) => (
              <LatencyListValues values={row.latency_percentiles} />
            ),
          },
        ]
      : []),
    {
      ...sortColumn("avg_ttft_ms", label("firstAnswer"), 130),
      render: (_, row) => number(row.metrics?.avg_ttft_ms),
    },
    ...(showLatency
      ? [
          {
            key: "ttft_percentiles",
            width: 230,
            align: "right" as const,
            title: label("firstAnswerPercentiles"),
            render: (_: unknown, row: AgentMonitoringRow) => (
              <LatencyListValues
                values={firstAnswerLatency.get(
                  resourceKey(row.tenant_id, row.agent_id)
                )}
              />
            ),
          },
        ]
      : []),
    {
      ...sortColumn("success_rate", t("ops.monitoring.agent.successCard"), 104),
      render: (_, row) =>
        formatMonitoringTableRate(
          row.metrics ? getAgentSuccessRate(row.metrics) : null,
          i18n.language
        ),
    },
    {
      title: label("action"),
      key: "action",
      width: 126,
      ellipsis: true,
      render: (_, row) => {
        const key = resourceKey(row.tenant_id, row.agent_id);
        const available = canViewStatistics(key);
        return (
          <Tooltip title={available ? undefined : label("outsideDirectory")}>
            <span>
              <Button
                type="link"
                size="small"
                disabled={!available || key === selectedResource}
                onClick={() => onViewStatistics(key)}
              >
                {label("view")}
              </Button>
            </span>
          </Tooltip>
        );
      },
    },
  ];
  const onTableChange: NonNullable<
    TableProps<AgentMonitoringRow>["onChange"]
  > = (_pagination, _filters, sorter, extra) => {
    if (extra.action !== "sort" || Array.isArray(sorter)) return;
    setList((current) => ({
      ...current,
      page: 1,
      sortBy: sorter.order ? (sorter.columnKey as AgentListSort) : "name",
      descending: sorter.order === "descend",
    }));
  };

  return (
    <section
      aria-labelledby={titleId}
      aria-busy={loading || details.isFetching}
      className={styles.details}
    >
      <h2 id={titleId} className={styles.detailsHeading}>
        {label("title")}
      </h2>
      {details.isError && (
        <Alert type="error" showIcon title={label("failed")} />
      )}
      <Table<AgentMonitoringRow>
        className={styles.detailsTable}
        tableLayout="fixed"
        columns={columns}
        dataSource={response?.data.items ?? []}
        rowKey={(row) => resourceKey(row.tenant_id, row.agent_id)}
        loading={loading || details.isFetching}
        pagination={false}
        locale={{
          emptyText:
            loading || details.isFetching || details.isError ? null : (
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
        onChange={onTableChange}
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
            t("ops.monitoring.agent.details.total", { total: number(count) })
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
