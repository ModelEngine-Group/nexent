// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { keepPreviousData, useQueries, useQuery } from "@tanstack/react-query";
import { Alert, Button, Empty, Pagination, Table, Tooltip } from "antd";
import type { TableProps } from "antd";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { fetchAgentList } from "@/services/agentConfigService";
import { getAgentMonitoringList } from "@/services/agentMonitoringService";
import type {
  AgentListRequest,
  AgentListSort,
  AgentMonitoringRow,
} from "@/types/agentMonitoring";
import type { OperationsResource } from "@/types/operations";
import { getAgentSuccessRate } from "./agentMonitoringValues";
import {
  formatMonitoringTableNumber,
  formatMonitoringTableRate,
  MonitoringTokenCell,
} from "./components/shared/monitoringTableValues";
import type { useAgentMonitoring } from "./useAgentMonitoring";
import { resourceKey } from "./useMonitoringDirectories";
import { MonitoringColumnSearch } from "./components/shared/MonitoringColumnSearch";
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
  const details = useQuery({
    queryKey: [...queryKey, "list", request],
    queryFn: ({ signal }) =>
      getAgentMonitoringList(selection!, request, signal),
    enabled: selection !== null,
    placeholderData: keepPreviousData,
  });
  const response = details.isPlaceholderData ? undefined : details.data;
  const statusTenants = canReadInventory
    ? Array.from(
        new Set(
          response?.data.items
            .filter(
              (row) =>
                row.is_current &&
                !row.agent_deleted &&
                row.current_version_no != null
            )
            .map((row) => row.tenant_id)
        )
      )
    : [];
  const availabilityQueries = useQueries({
    queries: statusTenants.map((tenantId) => ({
      queryKey: [...queryKey, "availability", tenantId],
      queryFn: async () => {
        const result = await fetchAgentList(tenantId);
        if (!result.success) throw new Error(result.message);
        return result.data;
      },
      staleTime: 60_000,
      retry: false,
    })),
  });
  const availabilityByAgent = new Map<string, boolean>();
  statusTenants.forEach((tenantId, index) => {
    const lookup = availabilityQueries[index];
    if (!lookup.isSuccess) return;
    for (const agent of lookup.data) {
      if (
        agent.is_published === true &&
        typeof agent.is_available === "boolean"
      ) {
        availabilityByAgent.set(
          resourceKey(tenantId, agent.id),
          agent.is_available
        );
      }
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
    title: string
  ): NonNullable<TableProps<AgentMonitoringRow>["columns"]>[number] => ({
    key,
    title,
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
      render: (name: AgentMonitoringRow["name"]) => name || "—",
    },
    {
      title: label("model"),
      key: "model",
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
      render: (_, row) => {
        if (row.agent_deleted) return label("statusDeleted");
        if (!row.is_current || row.current_version_no === undefined) {
          return <span title={label("statusMissing")}>—</span>;
        }
        if (row.current_version_no === null) return label("statusUnpublished");
        const available = availabilityByAgent.get(
          resourceKey(row.tenant_id, String(row.agent_id))
        );
        if (available === undefined) {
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
      ...sortColumn("execution_count", t("ops.monitoring.agent.execution")),
      render: (_, row) => number(row.metrics?.execution_count),
    },
    {
      ...sortColumn("total_tokens", t("ops.monitoring.agent.tokenCard")),
      render: (_, row) => (
        <MonitoringTokenCell
          className={styles.tokenValue}
          value={row.tokens?.total_tokens?.value}
          language={i18n.language}
        />
      ),
    },
    {
      ...sortColumn("avg_duration_ms", label("duration")),
      render: (_, row) => number(row.metrics?.avg_duration_ms),
    },
    {
      ...sortColumn("avg_ttft_ms", label("firstToken")),
      render: (_, row) => number(row.metrics?.avg_ttft_ms),
    },
    {
      ...sortColumn("success_rate", t("ops.monitoring.agent.successCard")),
      render: (_, row) =>
        formatMonitoringTableRate(
          row.metrics ? getAgentSuccessRate(row.metrics) : null,
          i18n.language
        ),
    },
    {
      title: label("action"),
      key: "action",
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
        scroll={{ x: 1140 }}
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
