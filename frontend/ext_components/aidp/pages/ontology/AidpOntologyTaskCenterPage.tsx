// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Breadcrumb,
  Button,
  ConfigProvider,
  Input,
  Pagination,
  Popover,
  Select,
  Table,
  Tooltip,
  type TableColumnsType,
} from "antd";
import { ReloadOutlined, SearchOutlined } from "@ant-design/icons";

import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import { aidpKnowledgeVisualTheme } from "@/ext_components/aidp/shared/styles/aidpKnowledgeVisualTheme";
import typography from "@/ext_components/aidp/shared/styles/aidpKnowledgeTypography.module.css";
import tableStyles from "@/ext_components/aidp/shared/styles/AidpOntologyTable.module.css";
import aidpOntologyService from "@/ext_components/aidp/shared/services/aidpOntologyService";
import type { AidpOntologyTask } from "@/ext_components/aidp/shared/types/ontology";
import {
  formatAidpDateTime,
  parseAidpDateTime,
} from "@/ext_components/aidp/shared/utils/aidpTime";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import {
  ONTOLOGY_TASK_STATUS_COLOR,
  ONTOLOGY_TASK_TYPES,
  ontologyTaskErrorInfo,
  ontologyTaskStatus,
  ontologyTaskStatusLabel,
  ontologyTaskTypeLabel,
  type OntologyTaskErrorInfo,
  type OntologyTaskStatus,
} from "@/ext_components/aidp/shared/utils/aidpOntologyTasks";
import styles from "./AidpOntologyTaskCenterPage.module.css";

const PAGE_SIZE_OPTIONS = [10, 20, 50, 100] as const;
const DEFAULT_PAGE_SIZE = 10;

const SUMMARY_STATUSES: {
  status: OntologyTaskStatus;
  labelKey: string;
}[] = [
  { status: "queued", labelKey: "aidpKnowledge.ontologyTaskStatQueued" },
  { status: "running", labelKey: "aidpKnowledge.ontologyTaskStatRunning" },
  { status: "success", labelKey: "aidpKnowledge.ontologyTaskStatSuccess" },
  { status: "failed", labelKey: "aidpKnowledge.ontologyTaskStatFailed" },
  {
    status: "partial_success",
    labelKey: "aidpKnowledge.ontologyTaskStatPartial",
  },
  {
    status: "terminated",
    labelKey: "aidpKnowledge.ontologyTaskStatTerminated",
  },
];

interface TaskRow {
  key: string;
  task_id: string;
  task_type: string;
  description: string;
  status: OntologyTaskStatus;
  progress: number;
  start_time: AidpOntologyTask["start_time"];
  end_time: AidpOntologyTask["end_time"];
  error: OntologyTaskErrorInfo | null;
}

const toTaskRow = (task: AidpOntologyTask, index: number): TaskRow => ({
  key: task.task_id ?? `${task.task_type ?? "task"}-${index}`,
  task_id: task.task_id ?? "—",
  task_type: task.task_type ?? "",
  description: task.description,
  status: ontologyTaskStatus(task.status),
  progress: task.progress ?? 0,
  start_time: task.start_time,
  end_time: task.end_time,
  error: ontologyTaskErrorInfo(task.error_message),
});

const timeValue = (value: AidpOntologyTask["start_time"]): number =>
  parseAidpDateTime(value)?.valueOf() ?? 0;

const AidpOntologyTaskCenterPage: React.FC = () => {
  const { t, i18n } = useTranslation();
  const params = useParams();
  const locale = (params?.locale as string) || "zh";
  const scope = useAidpQueryScope();
  const [{ page, lastTotal }, setPagination] = useState<{
    page: number;
    lastTotal?: number;
  }>({ page: 1 });
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [taskType, setTaskType] = useState<string>();
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [keyword, setKeyword] = useState("");
  const [detailKey, setDetailKey] = useState<string | null>(null);

  const selectedTypes = useMemo(
    () => (taskType ? [taskType] : ONTOLOGY_TASK_TYPES),
    [taskType]
  );

  const tasksQuery = useQuery({
    queryKey: [
      ...scope.key,
      "ontology-task-center",
      i18n.language,
      page,
      pageSize,
      taskType,
    ],
    queryFn: ({ signal }) =>
      aidpOntologyService.listTasks(page, pageSize, selectedTypes, signal),
    enabled: scope.enabled,
    retry: false,
  });

  const rows = useMemo(
    () => (tasksQuery.data?.value ?? []).map(toTaskRow),
    [tasksQuery.data?.value]
  );
  const totalCount = tasksQuery.data?.total_count ?? lastTotal ?? 0;
  const totalReliable = tasksQuery.data?.total_reliable !== false;
  const pageCount = Math.max(1, Math.ceil(totalCount / pageSize));

  const counts = useMemo(() => {
    const result: Record<OntologyTaskStatus, number> = {
      queued: 0,
      running: 0,
      success: 0,
      failed: 0,
      partial_success: 0,
      terminated: 0,
    };
    rows.forEach((row) => {
      result[row.status] += 1;
    });
    return result;
  }, [rows]);

  const visibleRows = useMemo(() => {
    const query = keyword.trim().toLowerCase();
    if (!query) return rows;
    return rows.filter((row) => {
      const name = ontologyTaskTypeLabel(t, row.task_type);
      return (
        name.toLowerCase().includes(query) ||
        row.task_type.toLowerCase().includes(query) ||
        row.task_id.toLowerCase().includes(query)
      );
    });
  }, [keyword, rows, t]);

  const errorMessage = tasksQuery.isError
    ? getAidpErrorMessage(
        tasksQuery.error,
        t,
        t("aidpKnowledge.ontologyTaskLoadFailed")
      )
    : undefined;

  const renderStatus = (row: TaskRow) => {
    const label = ontologyTaskStatusLabel(t, row.status);
    return (
      <div className={styles.statusCell}>
        <div className={styles.statusLine}>
          <span className={styles.statusLabel}>
            <span
              className={styles.statusDot}
              style={{ background: ONTOLOGY_TASK_STATUS_COLOR[row.status] }}
              aria-hidden="true"
            />
            {label}
          </span>
          <span className={styles.progressValue}>{row.progress}%</span>
        </div>
        <span
          className={styles.progressTrack}
          role="progressbar"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={row.progress}
        >
          <span
            className={styles.progressBar}
            style={{
              width: `${Math.min(100, Math.max(0, row.progress))}%`,
              background: ONTOLOGY_TASK_STATUS_COLOR[row.status],
            }}
          />
        </span>
      </div>
    );
  };

  const columns: TableColumnsType<TaskRow> = [
    {
      title: t("aidpKnowledge.ontologyTaskColumnName"),
      dataIndex: "task_type",
      key: "name",
      width: 150,
      filters: [
        { value: "", text: t("aidpKnowledge.taskAll") },
        ...ONTOLOGY_TASK_TYPES.map((value) => ({
          value,
          text: ontologyTaskTypeLabel(t, value),
        })),
      ],
      filterMultiple: false,
      filteredValue: taskType ? [taskType] : [],
      render: (_value: string, record: TaskRow) => (
        <Tooltip title={ontologyTaskTypeLabel(t, record.task_type)}>
          <span className={styles.nameCell}>
            {ontologyTaskTypeLabel(t, record.task_type)}
          </span>
        </Tooltip>
      ),
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnId"),
      dataIndex: "task_id",
      key: "task_id",
      width: 110,
      render: (value: string) => value || "—",
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnDescription"),
      dataIndex: "description",
      key: "description",
      width: 360,
      render: (value: string) => (
        <Tooltip title={value || undefined} placement="topLeft">
          <span className={styles.descriptionCell}>{value || "—"}</span>
        </Tooltip>
      ),
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnStatus"),
      dataIndex: "status",
      key: "status",
      width: 260,
      filters: [
        { value: "all", text: t("aidpKnowledge.taskAll") },
        ...SUMMARY_STATUSES.map(({ status: value }) => ({
          value,
          text: ontologyTaskStatusLabel(t, value),
        })),
      ],
      filterMultiple: false,
      filteredValue: statusFilter === "all" ? [] : [statusFilter],
      onFilter: (value, record) => value === "all" || record.status === value,
      render: (_value: OntologyTaskStatus, record: TaskRow) =>
        renderStatus(record),
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnStart"),
      dataIndex: "start_time",
      key: "start_time",
      width: 180,
      sorter: (a, b) => timeValue(a.start_time) - timeValue(b.start_time),
      render: (value: AidpOntologyTask["start_time"]) =>
        formatAidpDateTime(value),
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnEnd"),
      dataIndex: "end_time",
      key: "end_time",
      width: 180,
      sorter: (a, b) => timeValue(a.end_time) - timeValue(b.end_time),
      render: (value: AidpOntologyTask["end_time"]) =>
        value ? formatAidpDateTime(value) : "—",
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnCreator"),
      dataIndex: "creator",
      key: "creator",
      width: 110,
      render: () => "—",
    },
    {
      title: t("aidpKnowledge.ontologyColumnActions"),
      key: "actions",
      width: 110,
      fixed: "right",
      render: (_value, record) => (
        <Popover
          trigger="click"
          placement="bottomRight"
          arrow={false}
          styles={{ container: { padding: 0 } }}
          open={detailKey === record.key}
          onOpenChange={(open) => setDetailKey(open ? record.key : null)}
          content={
            <div className={styles.detailPopover}>
              <div className={styles.detailTitle}>
                {record.error
                  ? t("aidpKnowledge.ontologyTaskFailureTitle")
                  : t("aidpKnowledge.ontologyTaskDetailTitle")}
              </div>
              {record.error ? (
                <>
                  {record.error.code && (
                    <div className={styles.failureBlock}>
                      <span className={styles.failureLabel}>
                        {t("aidpKnowledge.ontologyTaskErrorCode")}
                      </span>
                      <span className={styles.failureValue}>
                        {record.error.code}
                      </span>
                    </div>
                  )}
                  {record.error.message && (
                    <div className={styles.failureBlock}>
                      <span className={styles.failureLabel}>
                        {t("aidpKnowledge.ontologyTaskErrorReason")}
                      </span>
                      <span className={styles.failureValue}>
                        {record.error.message}
                      </span>
                    </div>
                  )}
                </>
              ) : (
                <>
                  <div className={styles.failureBlock}>
                    <span className={styles.failureLabel}>
                      {t("aidpKnowledge.ontologyTaskColumnDescription")}
                    </span>
                    <span className={styles.failureValue}>
                      {record.description || "—"}
                    </span>
                  </div>
                  <div className={styles.failureBlock}>
                    <span className={styles.failureLabel}>
                      {t("aidpKnowledge.ontologyTaskColumnStatus")}
                    </span>
                    <span className={styles.failureValue}>
                      {ontologyTaskStatusLabel(t, record.status)} ·{" "}
                      {record.progress}%
                    </span>
                  </div>
                </>
              )}
            </div>
          }
        >
          <Button type="link" size="small" className={styles.actionLink}>
            {t("aidpKnowledge.taskDetails")}
          </Button>
        </Popover>
      ),
    },
  ];

  const summaryItems = SUMMARY_STATUSES.filter(
    ({ status }) =>
      (status !== "partial_success" && status !== "terminated") ||
      counts[status] > 0
  ).map((item) => ({
    status: item.status,
    label: t(item.labelKey, { count: counts[item.status] }),
  }));

  return (
    <ConfigProvider theme={aidpKnowledgeVisualTheme}>
      <div
        className={`${typography.page} ${styles.page} flex h-full min-h-0 w-full flex-col gap-4 overflow-y-auto`}
      >
        <Breadcrumb
          items={[
            {
              title: (
                <Link
                  href={`/${locale}/knowledges/ontology`}
                  className={typography.breadcrumbLink}
                >
                  {t("aidpKnowledge.ontologyTitle")}
                </Link>
              ),
            },
            {
              title: (
                <span className={typography.pageTitle}>
                  {t("aidpKnowledge.ontologyTaskCenterTitle")}
                </span>
              ),
            },
          ]}
        />
        <section
          className={`${styles.panel} flex min-h-[360px] flex-1 flex-col`}
        >
          <div className={styles.toolbar}>
            <Input
              allowClear
              className={styles.searchInput}
              prefix={<SearchOutlined />}
              placeholder={t("aidpKnowledge.ontologyTaskSearchPlaceholder")}
              value={keyword}
              onChange={(event) => {
                setKeyword(event.target.value);
                setDetailKey(null);
              }}
            />
            <Button
              aria-label={t("aidpKnowledge.refresh")}
              icon={<ReloadOutlined spin={tasksQuery.isFetching} />}
              disabled={tasksQuery.isFetching}
              onClick={() => {
                setDetailKey(null);
                void tasksQuery.refetch();
              }}
            />
            <div className={styles.statusSummary}>
              <span className={styles.statusSummaryLabel}>
                {t("aidpKnowledge.ontologyTaskStatusSummary")}
              </span>
              <span className={styles.statusSummaryItem}>
                {t("aidpKnowledge.ontologyTaskStatTotal", {
                  count: rows.length,
                })}
              </span>
              {summaryItems.map((item) => (
                <span key={item.status} className={styles.statusSummaryItem}>
                  <span
                    className={styles.statusDot}
                    style={{
                      background: ONTOLOGY_TASK_STATUS_COLOR[item.status],
                    }}
                    aria-hidden="true"
                  />
                  {item.label}
                </span>
              ))}
            </div>
          </div>
          {errorMessage && (
            <Alert
              type="error"
              showIcon
              className={styles.errorAlert}
              title={errorMessage}
            />
          )}
          <div className={styles.tableArea}>
            <Table<TaskRow>
              className={tableStyles.table}
              rowKey="key"
              size="middle"
              columns={columns}
              dataSource={visibleRows}
              loading={tasksQuery.isLoading}
              pagination={false}
              tableLayout="fixed"
              scroll={{ x: 1460 }}
              onChange={(_pagination, filters) => {
                const selectedType = filters.name?.[0];
                const nextType =
                  typeof selectedType === "string" && selectedType
                    ? selectedType
                    : undefined;
                if (nextType !== taskType) {
                  setTaskType(nextType);
                  setPagination({ page: 1 });
                }
                const selectedStatus = filters.status?.[0];
                setStatusFilter(
                  typeof selectedStatus === "string" && selectedStatus
                    ? selectedStatus
                    : "all"
                );
                setDetailKey(null);
              }}
              locale={{
                emptyText: tasksQuery.isError
                  ? null
                  : keyword.trim() || statusFilter !== "all"
                    ? t("aidpKnowledge.ontologyTaskSearchEmpty")
                    : t("aidpKnowledge.ontologyTaskEmpty"),
              }}
            />
          </div>
          {(totalCount > 0 || page > 1) && (
            <div className={styles.footer}>
              <span>
                {t("aidpKnowledge.ontologyTaskTotal", {
                  count: totalReliable ? totalCount : visibleRows.length,
                })}
              </span>
              <div className={styles.footerRight}>
                {totalReliable && pageCount > 1 && (
                  <Pagination
                    size="small"
                    current={page}
                    pageSize={pageSize}
                    total={totalCount}
                    showSizeChanger={false}
                    onChange={(nextPage) => {
                      setDetailKey(null);
                      setPagination({ page: nextPage, lastTotal: totalCount });
                    }}
                  />
                )}
                <Select
                  className={styles.pageSize}
                  aria-label={t("aidpKnowledge.pageSize")}
                  value={pageSize}
                  onChange={(nextSize) => {
                    setDetailKey(null);
                    setPageSize(nextSize);
                    setPagination({ page: 1 });
                  }}
                  options={PAGE_SIZE_OPTIONS.map((size) => ({
                    value: size,
                    label: t("aidpKnowledge.pageSizeOption", { size }),
                  }))}
                />
              </div>
            </div>
          )}
        </section>
      </div>
    </ConfigProvider>
  );
};

export default AidpOntologyTaskCenterPage;
