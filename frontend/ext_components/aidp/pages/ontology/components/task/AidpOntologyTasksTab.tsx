// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Button,
  Popover,
  Table,
  Typography,
  type TableColumnsType,
} from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";

import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import aidpOntologyService from "@/ext_components/aidp/shared/services/aidpOntologyService";
import type { AidpOntologyTask } from "@/ext_components/aidp/shared/types/ontology";
import AidpPagination from "@/ext_components/aidp/shared/components/AidpPagination";
import { formatAidpDateTime } from "@/ext_components/aidp/shared/utils/aidpTime";
import AidpResizableTitle, {
  type AidpResizableTitleProps,
} from "@/ext_components/aidp/pages/knowledge-list/AidpResizableTitle";
import { AIDP_MIN_COLUMN_WIDTH } from "@/ext_components/aidp/pages/knowledge-list/utils/aidpKnowledgeColumnWidths";
import { useAidpOntologyColumnWidths } from "@/ext_components/aidp/shared/hooks/useAidpOntologyColumnWidths";
import tableStyles from "@/ext_components/aidp/shared/styles/AidpOntologyTable.module.css";
import styles from "./AidpOntologyTasksTab.module.css";

type TaskStatus =
  | "queued"
  | "running"
  | "success"
  | "failed"
  | "partial_success"
  | "terminated";

interface TaskRow {
  id: string;
  name: string;
  status: TaskStatus;
  progress: number;
  startTime: string;
  endTime: string | null;
  errorReason?: string;
}

const TASK_STATUS_MAP: Record<string, TaskStatus> = {
  pending: "queued",
  queued: "queued",
  running: "running",
  processing: "running",
  completed: "success",
  success: "success",
  succeeded: "success",
  failed: "failed",
  partial_success: "partial_success",
  error: "failed",
  terminated: "terminated",
  canceled: "terminated",
  cancelled: "terminated",
};

/** Map one confirmed AIDP task row into the table row shape. */
const toTaskRow = (task: AidpOntologyTask): TaskRow => ({
  id: task.task_id ?? "—",
  name: task.task_type ?? "—",
  status: TASK_STATUS_MAP[String(task.status ?? "").toLowerCase()] ?? "queued",
  progress: task.progress ?? 0,
  startTime: formatAidpDateTime(task.start_time),
  endTime: task.end_time ? formatAidpDateTime(task.end_time) : null,
  errorReason:
    typeof task.error_message === "string"
      ? task.error_message.trim()
      : undefined,
});

function TaskFailure({ raw }: { raw: string }) {
  const { t, i18n } = useTranslation();
  let failure: unknown;
  try {
    failure = JSON.parse(raw);
  } catch {
    // Older tasks store plain text instead of an error envelope.
    return <>{raw}</>;
  }
  if (!failure || typeof failure !== "object") return <>{raw}</>;
  const { message_zh, message_en, code, detail } = failure as Record<
    string,
    unknown
  >;
  const languages = i18n.language.startsWith("zh")
    ? [message_zh, message_en]
    : [message_en, message_zh];
  const reason = languages.find(
    (text): text is string => typeof text === "string" && !!text.trim()
  );
  const hasCode =
    typeof code === "number" || (typeof code === "string" && code.trim());
  const hasDetail =
    typeof detail === "string"
      ? !!detail.trim()
      : detail != null &&
        (typeof detail !== "object" || Object.keys(detail).length > 0);
  if (!reason && !hasCode && !hasDetail) return <>{raw}</>;
  return (
    <>
      {reason && <div>{reason}</div>}
      {hasCode && (
        <div>
          {t("aidpKnowledge.ontologyTaskErrorCode")}{" "}
          <Typography.Text copyable>{String(code)}</Typography.Text>
        </div>
      )}
      {hasDetail && (
        <details open={!reason}>
          <summary>{t("aidpKnowledge.ontologyTaskRawDetail")}</summary>
          {typeof detail === "string"
            ? detail
            : JSON.stringify(detail, null, 2)}
        </details>
      )}
    </>
  );
}

const TASK_TYPES = [
  "ontology_import",
  "ontology_edit",
  "ontology_delete",
  "ontology_auto_extract",
  "metadata_import",
  "metadata_edit",
  "metadata_delete",
  "metadata_index_create",
  "metadata_unbind",
  "kg_chunk_orthogonal",
  "ontology_chunk_unbind",
  "ontology_tag_clear",
];

const localizedTaskType = (t: (key: string) => string, raw: string): string => {
  const key = `aidpKnowledge.ontologyTaskType.${raw}`;
  const label = t(key);
  return label === key ? t("aidpKnowledge.ontologyTaskType.unknown") : label;
};

const STATUS_COLOR: Record<TaskStatus, string> = {
  queued: "#8c8c8c",
  running: "#0067d1",
  success: "#15a46e",
  failed: "#e02128",
  partial_success: "#d97706",
  terminated: "#e02128",
};

const AidpOntologyTasksTab: React.FC = () => {
  const { t, i18n } = useTranslation();
  const scope = useAidpQueryScope();
  const [{ page, lastTotal }, setPagination] = useState<{
    page: number;
    lastTotal?: number;
  }>({ page: 1 });
  const [taskType, setTaskType] = useState<string>();
  const [pageSize, setPageSize] = useState(10);

  const tasksQuery = useQuery({
    queryKey: [
      ...scope.key,
      "ontology-tasks",
      i18n.language,
      page,
      pageSize,
      taskType,
    ],
    queryFn: ({ signal }) =>
      aidpOntologyService.listTasks(page, pageSize, taskType, signal),
    enabled: scope.enabled,
    retry: false,
  });

  // Keep the last known total for navigation if the requested page fails.
  const total =
    tasksQuery.data?.total_reliable === false
      ? undefined
      : (tasksQuery.data?.total_count ?? lastTotal);
  const rows = useMemo(
    () => (tasksQuery.data?.value ?? []).map(toTaskRow),
    [tasksQuery.data?.value]
  );
  const statusLabel = (status: TaskStatus) =>
    t(`aidpKnowledge.ontologyTaskStatus.${status}`);

  const taskNameLabel = (raw: string) => localizedTaskType(t, raw);

  const columns: TableColumnsType<TaskRow> = [
    {
      title: t("aidpKnowledge.ontologyTaskColumnName"),
      dataIndex: "name",
      key: "name",
      filters: [
        { value: "", text: t("aidpKnowledge.taskAll") },
        ...TASK_TYPES.map((value) => ({
          text: taskNameLabel(value),
          value,
        })),
      ],
      filterMultiple: false,
      filteredValue: [taskType ?? ""],
      render: taskNameLabel,
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnId"),
      dataIndex: "id",
      key: "id",
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnStatus"),
      dataIndex: "status",
      key: "status",
      render: (_value, record) => (
        <div className={styles.statusCell}>
          <div className={styles.statusLine}>
            <span className={styles.statusLabel}>
              <span
                className={styles.statusDot}
                style={{ background: STATUS_COLOR[record.status] }}
                aria-hidden="true"
              />
              {statusLabel(record.status)}
            </span>
            <span className={styles.progressValue}>{record.progress}%</span>
          </div>
          <span
            className={styles.progressTrack}
            role="progressbar"
            aria-label={statusLabel(record.status)}
            aria-valuenow={record.progress}
          >
            <span
              className={styles.progressBar}
              style={{
                width: `${record.progress}%`,
                background: STATUS_COLOR[record.status],
              }}
            />
          </span>
        </div>
      ),
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnStart"),
      dataIndex: "startTime",
      key: "startTime",
    },
    {
      title: t("aidpKnowledge.ontologyTaskColumnEnd"),
      dataIndex: "endTime",
      key: "endTime",
      render: (value: string | null) => value || "—",
    },
    {
      title: t("aidpKnowledge.ontologyColumnActions"),
      key: "actions",
      fixed: "right",
      render: (_value, record) =>
        record.status !== "success" && record.errorReason ? (
          <Popover
            trigger="click"
            placement="left"
            title={t("aidpKnowledge.ontologyTaskFailureTitle")}
            content={
              <div className={styles.failureDetail}>
                <TaskFailure raw={record.errorReason} />
              </div>
            }
          >
            <Button type="link" size="small" className={styles.detailButton}>
              {t("aidpKnowledge.ontologyTaskFailureDetail")}
            </Button>
          </Popover>
        ) : null,
    },
  ];

  const columnKeys = columns.map((column) => String(column.key));
  const { tableContainer, columnWidths, totalWidth, handleResize } =
    useAidpOntologyColumnWidths(columnKeys, {
      name: 1.3,
      id: 1,
      status: 2.0,
      startTime: 1.3,
      endTime: 1.3,
      actions: 0.8,
    });
  const resizableColumns = columns.map((column, index) => {
    const key = columnKeys[index];
    const nextKey = columnKeys[index + 1];
    return {
      ...column,
      width: columnWidths[key],
      onHeaderCell: () =>
        ({
          width: columnWidths[key],
          maxWidth: nextKey
            ? columnWidths[key] + columnWidths[nextKey] - AIDP_MIN_COLUMN_WIDTH
            : undefined,
          "data-column-key": key,
          onResize: nextKey
            ? (delta: number, rendered: Record<string, number>) =>
                handleResize(key, nextKey, delta, rendered)
            : undefined,
        }) as AidpResizableTitleProps,
    };
  });

  return (
    <div className={tableStyles.tab}>
      <div className={tableStyles.toolbarActions}>
        <Button
          type="text"
          aria-label={t("aidpKnowledge.refresh")}
          icon={<ReloadOutlined spin={tasksQuery.isFetching} />}
          onClick={() => void tasksQuery.refetch()}
        />
      </div>
      <div className={tableStyles.tableArea} ref={tableContainer}>
        <Table<TaskRow>
          rowKey="id"
          size="middle"
          className={tableStyles.table}
          columns={resizableColumns}
          onChange={(_, filters) => {
            const type = filters.name?.[0];
            setTaskType(typeof type === "string" && type ? type : undefined);
            setPagination({ page: 1 });
          }}
          dataSource={rows}
          loading={tasksQuery.isLoading}
          pagination={false}
          tableLayout="fixed"
          components={{ header: { cell: AidpResizableTitle } }}
          scroll={{ x: totalWidth }}
          locale={{
            emptyText: tasksQuery.isError
              ? t("aidpKnowledge.ontologyTaskLoadFailed")
              : taskType
                ? t("aidpKnowledge.ontologyTaskSearchEmpty")
                : t("aidpKnowledge.ontologyTaskEmpty"),
          }}
        />
      </div>
      {(rows.length > 0 || (tasksQuery.isError && page > 1)) && (
        <AidpPagination
          currentPage={page}
          pageSize={pageSize}
          total={total ?? rows.length}
          totalReliable={total !== undefined}
          hasMore={Boolean(tasksQuery.data?.has_more)}
          onPageChange={(nextPage) =>
            setPagination({ page: nextPage, lastTotal: total })
          }
          onPageSizeChange={(nextSize) => {
            setPageSize(nextSize);
            setPagination({ page: 1 });
          }}
        />
      )}
    </div>
  );
};

export default AidpOntologyTasksTab;
