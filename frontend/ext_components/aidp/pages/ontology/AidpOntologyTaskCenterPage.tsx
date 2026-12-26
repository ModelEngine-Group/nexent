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
  Pagination,
  Popover,
  Select,
  Table,
  Tooltip,
  type TableColumnsType,
} from "antd";
import { ReloadOutlined } from "@ant-design/icons";

import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import { aidpKnowledgeVisualTheme } from "@/ext_components/aidp/shared/styles/aidpKnowledgeVisualTheme";
import typography from "@/ext_components/aidp/shared/styles/aidpKnowledgeTypography.module.css";
import tableStyles from "@/ext_components/aidp/shared/styles/AidpOntologyTable.module.css";
import aidpOntologyService from "@/ext_components/aidp/shared/services/aidpOntologyService";
import type { AidpOntologyTask } from "@/ext_components/aidp/shared/types/ontology";
import { formatAidpDateTime } from "@/ext_components/aidp/shared/utils/aidpTime";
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
      title: t("aidpKnowledge.ontologyTaskColumnId"),
      dataIndex: "task_id",
      key: "task_id",
      width: 100,
      render: (value: string) => value || "—",
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnType"),
      dataIndex: "task_type",
      key: "task_type",
      width: 184,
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
      title: t("aidpKnowledge.ontologyTaskColumnDescription"),
      dataIndex: "description",
      key: "description",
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
      width: 200,
      render: (_value: OntologyTaskStatus, record: TaskRow) =>
        renderStatus(record),
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnStart"),
      dataIndex: "start_time",
      key: "start_time",
      width: 180,
      render: (value: AidpOntologyTask["start_time"]) =>
        formatAidpDateTime(value),
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnEnd"),
      dataIndex: "end_time",
      key: "end_time",
      width: 180,
      render: (value: AidpOntologyTask["end_time"]) =>
        value ? formatAidpDateTime(value) : "—",
    },
    {
      title: t("aidpKnowledge.ontologyColumnActions"),
      key: "actions",
      width: 88,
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

  return (
    <ConfigProvider theme={aidpKnowledgeVisualTheme}>
      <div
        className={`${typography.page} ${styles.page} flex h-full min-h-0 w-full flex-col gap-4 overflow-y-auto`}
      >
        <div className="flex items-center justify-between gap-4">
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
          <Button
            aria-label={t("aidpKnowledge.refresh")}
            icon={<ReloadOutlined spin={tasksQuery.isFetching} />}
            disabled={tasksQuery.isFetching}
            onClick={() => {
              setDetailKey(null);
              void tasksQuery.refetch();
            }}
          />
        </div>
        <section
          className={`${styles.panel} flex min-h-[360px] flex-1 flex-col`}
        >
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
              dataSource={rows}
              loading={tasksQuery.isLoading}
              pagination={false}
              tableLayout="fixed"
              scroll={{ x: 1120 }}
              onChange={(_pagination, filters) => {
                const selectedType = filters.task_type?.[0];
                const nextType =
                  typeof selectedType === "string" && selectedType
                    ? selectedType
                    : undefined;
                if (nextType !== taskType) {
                  setTaskType(nextType);
                  setPagination({ page: 1 });
                }
                setDetailKey(null);
              }}
              locale={{
                emptyText: tasksQuery.isError
                  ? null
                  : t("aidpKnowledge.ontologyTaskEmpty"),
              }}
            />
          </div>
          {(totalCount > 0 || page > 1) && (
            <div className={styles.footer}>
              <span>
                {t("aidpKnowledge.ontologyTaskTotal", {
                  count: totalReliable ? totalCount : rows.length,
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
