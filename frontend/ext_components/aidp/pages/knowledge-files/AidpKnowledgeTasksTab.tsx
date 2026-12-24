// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { Alert, App, Button, Empty, Input, Table, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  InfoCircleOutlined,
  ReloadOutlined,
  SearchOutlined,
} from "@ant-design/icons";

import { aidpTextColumn } from "@/ext_components/aidp/shared/components/AidpOverflowText";
import type {
  AidpDocumentItem,
  AidpDocumentOperationItem,
} from "@/ext_components/aidp/shared/types/management";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { AIDP_UNKNOWN_VALUE } from "@/ext_components/aidp/shared/utils/aidpKnowledgeDisplay";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import log from "@/lib/logger";
import { useAidpUploadTasks } from "@/ext_components/aidp/pages/knowledge-files/hooks/useAidpUploadTasks";
import AidpPagination from "@/ext_components/aidp/shared/components/AidpPagination";
import AidpResizableTitle from "@/ext_components/aidp/pages/knowledge-list/AidpResizableTitle";
import {
  AIDP_DETAIL_PAGE_SIZE,
  TASK_COLUMN_MIN_WIDTHS,
  formatFailureTaskDateTime,
  formatFileSize,
  sumColumnWidths,
  withResizableHeaders,
} from "@/ext_components/aidp/pages/knowledge-files/utils/aidpKnowledgeDetailUtils";
import {
  buildTaskProgress,
  taskStatusMeta,
  TASK_STATUS_FILTERS,
} from "./utils/aidpTaskProgress";
import AidpTaskProgressDrawer from "./AidpTaskProgressDrawer";
import styles from "./AidpTaskProgress.module.css";

type TaskFilter = 0 | (typeof TASK_STATUS_FILTERS)[number]["value"];

interface AidpKnowledgeTasksTabProps {
  graphEnabled?: boolean;
  knowledgeBaseId: string;
  canEdit: boolean;
  /**
   * Combined page-level pause flag (parent pause prop plus page-level edit
   * modal). Tab-level dialogs mask the tab bar, so they cannot be open while
   * this tab is mounted and need no explicit gating here.
   */
  pollingPaused: boolean;
}

const UNKNOWN = AIDP_UNKNOWN_VALUE;

const AidpKnowledgeTasksTab: React.FC<AidpKnowledgeTasksTabProps> = ({
  knowledgeBaseId,
  graphEnabled = false,
  canEdit,
  pollingPaused,
}) => {
  const { t, i18n } = useTranslation();
  const { message, modal } = App.useApp();
  const [taskKeyword, setTaskKeyword] = useState("");
  const [taskStatus, setTaskStatus] = useState<TaskFilter>(0);
  const [taskParams, setTaskParams] = useState({
    page: 1,
    pageSize: AIDP_DETAIL_PAGE_SIZE,
    keyword: "",
  });
  const { page: taskPage, pageSize: taskPageSize } = taskParams;
  // The open detail is scoped to the knowledge base it was opened from, so
  // switching knowledge bases can never keep showing the previous file.
  const [detailState, setDetailState] = useState<{
    knowledgeBaseId: string;
    task: AidpDocumentItem;
  } | null>(null);
  const detailTask =
    detailState?.knowledgeBaseId === knowledgeBaseId ? detailState.task : null;
  const [retryingFileUuid, setRetryingFileUuid] = useState<string | null>(null);
  const [batchRetrying, setBatchRetrying] = useState(false);
  const [selectedTaskKeys, setSelectedTaskKeys] = useState<React.Key[]>([]);
  const [taskColumnWidths, setTaskColumnWidths] = useState<
    Record<string, number>
  >({});

  const tasksQuery = useAidpUploadTasks(
    knowledgeBaseId,
    taskPage,
    taskPageSize,
    taskParams.keyword,
    taskStatus,
    !pollingPaused
  );
  const tasks = useMemo(() => tasksQuery.data?.value ?? [], [tasksQuery.data]);
  // Keep the last visible History row if the task leaves the filtered page.
  const updatedTask =
    detailTask?.file_uuid &&
    tasks.find((row) => row.file_uuid === detailTask.file_uuid);
  if (updatedTask && updatedTask !== detailTask) {
    setDetailState({ knowledgeBaseId, task: updatedTask });
  }
  const taskTotal = tasksQuery.data?.total_count ?? tasks.length;
  const taskHasMore = tasksQuery.data?.has_more ?? false;
  const taskTotalReliable = tasksQuery.data?.total_reliable !== false;
  const taskStats = tasksQuery.data?.stats;
  const retentionDays = tasksQuery.data?.retention_days ?? 30;
  const retrying = batchRetrying || retryingFileUuid !== null;
  const loadingTasks = tasksQuery.isFetching;
  const { refetch: refetchTasks } = tasksQuery;
  const taskError = tasksQuery.isError
    ? getAidpErrorMessage(
        tasksQuery.error,
        t,
        t("aidpKnowledge.detailTasksLoadFailed")
      )
    : undefined;

  const selectedRetries = useMemo(() => {
    const selected = new Set(selectedTaskKeys);
    return tasks.filter(
      (task) =>
        task.file_uuid &&
        selected.has(task.file_uuid) &&
        taskStatusMeta(task.status).kind === "failed"
    );
  }, [selectedTaskKeys, tasks]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      const keyword = taskKeyword.trim();
      setTaskParams((current) =>
        current.keyword === keyword ? current : { ...current, keyword, page: 1 }
      );
    }, 300);
    return () => window.clearTimeout(timer);
  }, [taskKeyword]);

  // AIDP returns next_link on every page, so a filtered page that is exactly
  // full can still be the last one. Once such a page is found empty, return to
  // the previous page instead of leaving the tab blank.
  useEffect(() => {
    if (
      !tasksQuery.isSuccess ||
      tasksQuery.isFetching ||
      tasks.length ||
      taskPage <= 1
    )
      return;
    const lastPage = taskTotalReliable
      ? Math.max(1, Math.ceil(taskTotal / taskPageSize))
      : taskPage - 1;
    const frame = window.requestAnimationFrame(() =>
      setTaskParams((current) => ({
        ...current,
        page: Math.min(taskPage - 1, lastPage),
      }))
    );
    return () => window.cancelAnimationFrame(frame);
  }, [
    taskPage,
    taskPageSize,
    taskTotal,
    taskTotalReliable,
    tasks.length,
    tasksQuery.isFetching,
    tasksQuery.isSuccess,
  ]);

  const refreshTasks = useCallback(
    () => refetchTasks({ cancelRefetch: false }),
    [refetchTasks]
  );

  const retryFailureMessage = (failure?: AidpDocumentOperationItem) =>
    (i18n.language.startsWith("zh")
      ? failure?.reason_zh || failure?.reason_en
      : failure?.reason_en || failure?.reason_zh) ||
    failure?.message ||
    failure?.reason ||
    t("aidpKnowledge.retryTaskFailed");

  const handleRetry = async (single?: AidpDocumentItem) => {
    const files = single ? [single] : selectedRetries;
    if (!canEdit || !files.length) return;
    if (single) setRetryingFileUuid(single.file_uuid);
    else setBatchRetrying(true);
    try {
      const { summary, failed_list } =
        await aidpKnowledgeService.retryUploadTasks(
          knowledgeBaseId,
          files.map((task) => ({
            file_uuid: task.file_uuid,
            only_retry_graph: taskStatusMeta(task.status).code === 5,
          }))
        );
      const { success, failed } = summary;
      if (single) {
        if (failed) {
          message.error(retryFailureMessage(failed_list[0]));
          return;
        }
        message.success(t("aidpKnowledge.retryTaskSuccess"));
        setDetailState(null);
        setSelectedTaskKeys((keys) =>
          keys.filter((key) => key !== single.file_uuid)
        );
      } else {
        setSelectedTaskKeys(failed_list.map((item) => item.file_uuid));
        if (!failed) {
          message.success(t("aidpKnowledge.retryBatchSuccess", { success }));
        } else {
          const names = new Map(
            files.map((file) => [
              file.file_uuid,
              file.original_file_name || file.file_name,
            ])
          );
          const showResult = success ? modal.warning : modal.error;
          showResult({
            title: t(
              success
                ? "aidpKnowledge.retryBatchPartial"
                : "aidpKnowledge.retryBatchFailed",
              { success, failed }
            ),
            content: (
              <ul className="max-h-72 space-y-2 overflow-y-auto break-words">
                {failed_list.map((failure) => (
                  <li key={failure.file_uuid}>
                    <strong>
                      {names.get(failure.file_uuid) || failure.file_uuid}
                    </strong>
                    <div>{retryFailureMessage(failure)}</div>
                  </li>
                ))}
              </ul>
            ),
          });
        }
      }
    } catch (error) {
      log.error("Failed to retry AIDP upload tasks", {
        knowledgeBaseId,
        error,
      });
      message.error(
        getAidpErrorMessage(error, t, t("aidpKnowledge.retryTaskFailed"))
      );
    } finally {
      setRetryingFileUuid(null);
      setBatchRetrying(false);
      void refreshTasks();
    }
  };

  const renderTaskStatus = (record: AidpDocumentItem) => {
    const { meta, percent: progress } = buildTaskProgress(record, graphEnabled);
    const label = meta.labelKey ? t(meta.labelKey) : (record.status ?? UNKNOWN);
    return (
      <div className={styles.statusCell} data-state={meta.color}>
        <div className={styles.statusLine}>
          <span className={styles.statusLabel}>{label}</span>
          <span>{progress === null ? UNKNOWN : progress + "%"}</span>
        </div>
        <div
          className={styles.track}
          role="progressbar"
          aria-label={t("aidpKnowledge.taskStageProgress")}
          aria-valuenow={progress ?? undefined}
          aria-valuetext={
            progress === null
              ? t("aidpKnowledge.taskProgressUnavailable")
              : undefined
          }
        >
          <span style={{ width: (progress ?? 0) + "%" }} />
        </div>
      </div>
    );
  };

  const baseTaskColumns: ColumnsType<AidpDocumentItem> = [
    {
      title: t("aidpKnowledge.detailFileName"),
      dataIndex: "file_name",
      key: "file_name",
      fixed: "left",
      width: 224,
      ...aidpTextColumn,
    },
    {
      title: t("aidpKnowledge.detailFileType"),
      dataIndex: "file_type",
      key: "file_type",
      width: 70,
      render: (value?: string) => value || UNKNOWN,
    },
    {
      title: t("aidpKnowledge.detailFileSize"),
      dataIndex: "file_size",
      key: "file_size",
      width: 80,
      render: (value?: number | string) => formatFileSize(value),
    },
    {
      title: t("aidpKnowledge.detailUpdateTime"),
      dataIndex: "updated_at",
      key: "updated_at",
      width: 164,
      ...aidpTextColumn,
      render: (value?: string) =>
        aidpTextColumn.render(formatFailureTaskDateTime(value)),
    },
    {
      title: t("aidpKnowledge.detailUploadTime"),
      dataIndex: "created_at",
      key: "uploaded_at",
      width: 164,
      ...aidpTextColumn,
      render: (value?: string) =>
        aidpTextColumn.render(formatFailureTaskDateTime(value)),
    },
    {
      title: (
        <span className="inline-flex items-center gap-1 whitespace-nowrap">
          {t("aidpKnowledge.detailTaskStatus")}
          <Tooltip title={t("aidpKnowledge.taskStatusHelp")}>
            <InfoCircleOutlined className="text-gray-400" />
          </Tooltip>
        </span>
      ),
      dataIndex: "status",
      key: "status",
      width: 310,
      filters: [
        { value: 0, text: t("aidpKnowledge.taskAll") },
        ...TASK_STATUS_FILTERS.map(({ value, labelKey }) => ({
          value,
          text: t(labelKey),
        })),
      ],
      filterMultiple: false,
      filteredValue: [taskStatus],
      render: (_status: AidpDocumentItem["status"], record: AidpDocumentItem) =>
        renderTaskStatus(record),
    },
    {
      title: t("aidpKnowledge.detailOperation"),
      key: "actions",
      width: canEdit ? 176 : 92,
      fixed: "right",
      render: (_, record) => (
        <div className={styles.actions}>
          <Button
            type="link"
            size="small"
            onClick={() => setDetailState({ knowledgeBaseId, task: record })}
          >
            {t("aidpKnowledge.taskDetails")}
          </Button>
          {canEdit &&
            record.file_uuid &&
            taskStatusMeta(record.status).kind === "failed" && (
              <Button
                type="link"
                size="small"
                disabled={retrying}
                loading={retryingFileUuid === record.file_uuid}
                onClick={() => void handleRetry(record)}
              >
                {t("aidpKnowledge.retryTask")}
              </Button>
            )}
        </div>
      ),
    },
  ];
  const taskColumns = withResizableHeaders(
    baseTaskColumns,
    taskColumnWidths,
    TASK_COLUMN_MIN_WIDTHS,
    setTaskColumnWidths
  );

  return (
    <>
      <section className="flex min-h-[360px] flex-1 shrink-0 flex-col bg-white">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-3">
            <Input
              allowClear
              prefix={<SearchOutlined className="text-gray-400" />}
              value={taskKeyword}
              onChange={(event) => {
                setSelectedTaskKeys([]);
                setTaskKeyword(event.target.value);
              }}
              placeholder={t("aidpKnowledge.detailFileSearch")}
              style={{ width: 220, maxWidth: "100%" }}
            />
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-gray-600">
              <Tooltip
                title={t("aidpKnowledge.taskRetention", {
                  days: retentionDays,
                })}
              >
                <span className="inline-flex shrink-0 cursor-help items-center gap-1 text-gray-500">
                  {t("aidpKnowledge.taskStatusSummary", {
                    days: retentionDays,
                  })}
                  <InfoCircleOutlined />
                </span>
              </Tooltip>
              <span className="text-gray-300">·</span>
              <span className="whitespace-nowrap">
                {t("aidpKnowledge.taskStatTotal", {
                  count: taskStats?.total ?? 0,
                })}
              </span>
              <span className="text-gray-300">·</span>
              <span className="inline-flex items-center gap-1 whitespace-nowrap">
                <i className="h-2 w-2 rounded-full bg-blue-500" />
                {t("aidpKnowledge.taskStatExtracting", {
                  count: taskStats?.extracting ?? 0,
                })}
              </span>
              <span className="text-gray-300">·</span>
              <span className="inline-flex items-center gap-1 whitespace-nowrap">
                <i className="h-2 w-2 rounded-full bg-red-500" />
                {t("aidpKnowledge.taskStatFailed", {
                  count: taskStats?.failed ?? 0,
                })}
              </span>
              <span className="text-gray-300">·</span>
              <span className="inline-flex items-center gap-1 whitespace-nowrap">
                <i className="h-2 w-2 rounded-full bg-green-500" />
                {t("aidpKnowledge.taskStatSuccess", {
                  count: taskStats?.success ?? 0,
                })}
              </span>
            </div>
          </div>
          <div className="ml-auto flex shrink-0 items-center gap-2">
            {canEdit && (
              <Button
                data-testid="task-batch-retry"
                disabled={!selectedRetries.length || retryingFileUuid !== null}
                loading={batchRetrying}
                onClick={() => void handleRetry()}
              >
                {t("aidpKnowledge.retryTask")}
              </Button>
            )}
            <Tooltip title={t("aidpKnowledge.refresh")}>
              <Button
                aria-label={t("aidpKnowledge.refresh")}
                icon={<ReloadOutlined spin={loadingTasks} />}
                onClick={() => void refreshTasks()}
              />
            </Tooltip>
          </div>
        </div>
        {taskError && (
          <Alert type="error" showIcon title={taskError} className="mb-4" />
        )}
        <div className="flex-1">
          <Table<AidpDocumentItem>
            rowKey={(record) => record.file_uuid || record.file_ino_no}
            className={styles.taskTable}
            columns={taskColumns}
            dataSource={tasks}
            loading={loadingTasks}
            rowSelection={
              canEdit
                ? {
                    selectedRowKeys: selectedTaskKeys,
                    onChange: (keys) => setSelectedTaskKeys(keys),
                    fixed: true,
                    columnWidth: 42,
                  }
                : undefined
            }
            onChange={(_pagination, filters) => {
              const selectedStatus = filters.status?.[0];
              setTaskStatus(
                TASK_STATUS_FILTERS.find(
                  ({ value }) => value === selectedStatus
                )?.value ?? 0
              );
              setSelectedTaskKeys([]);
              setTaskParams((current) => ({ ...current, page: 1 }));
            }}
            pagination={false}
            components={{
              header: { cell: AidpResizableTitle },
            }}
            scroll={{ x: sumColumnWidths(taskColumns) + (canEdit ? 42 : 0) }}
            locale={{
              emptyText: taskError ? null : (
                <Empty description={t("aidpKnowledge.detailTasksEmpty")} />
              ),
            }}
            size="small"
          />
        </div>
        <div className="mt-4 shrink-0 border-t border-gray-200 py-3">
          <AidpPagination
            currentPage={taskPage}
            pageSize={taskPageSize}
            total={taskTotal}
            totalReliable={taskTotalReliable}
            hasMore={taskHasMore}
            onPageChange={(page) => {
              setSelectedTaskKeys([]);
              setTaskParams((current) => ({ ...current, page }));
            }}
            onPageSizeChange={(pageSize) => {
              setSelectedTaskKeys([]);
              setTaskParams((current) => ({ ...current, pageSize, page: 1 }));
            }}
          />
        </div>
      </section>

      {detailTask && (
        <AidpTaskProgressDrawer
          key={detailTask.file_uuid}
          task={detailTask}
          graphEnabled={graphEnabled}
          canEdit={canEdit}
          retrying={retrying}
          onRetry={handleRetry}
          onClose={() => setDetailState(null)}
        />
      )}
    </>
  );
};

export default AidpKnowledgeTasksTab;
