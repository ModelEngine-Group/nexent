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

import type { AidpDocumentItem } from "@/ext_components/aidp/shared/types/management";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { AIDP_UNKNOWN_VALUE } from "@/ext_components/aidp/shared/utils/aidpKnowledgeDisplay";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import { ApiError } from "@/services/api";
import log from "@/lib/logger";
import { useAidpUploadTasks } from "@/ext_components/aidp/pages/knowledge-files/hooks/useAidpUploadTasks";
import AidpPagination from "@/ext_components/aidp/shared/components/AidpPagination";
import AidpResizableTitle from "@/ext_components/aidp/pages/knowledge-list/AidpResizableTitle";
import {
  AIDP_DETAIL_PAGE_SIZE,
  TASK_COLUMN_MIN_WIDTHS,
  TASK_STATUS_FILTERS,
  formatFailureTaskDateTime,
  formatFileSize,
  sumColumnWidths,
  withResizableHeaders,
} from "@/ext_components/aidp/pages/knowledge-files/utils/aidpKnowledgeDetailUtils";
import {
  buildTaskDetailStages,
  estimateTaskProgress,
  taskStatusMeta,
} from "./utils/aidpTaskProgress";
import AidpTaskProgressDrawer from "./AidpTaskProgressDrawer";
import styles from "./AidpTaskProgress.module.css";

type TaskFilter = 0 | (typeof TASK_STATUS_FILTERS)[number]["value"];

interface AidpKnowledgeTasksTabProps {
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
  canEdit,
  pollingPaused,
}) => {
  const { t, i18n } = useTranslation();
  const { message } = App.useApp();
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
  const taskTotal = tasksQuery.data?.total_count ?? tasks.length;
  const taskHasMore = tasksQuery.data?.has_more ?? false;
  const taskTotalReliable = tasksQuery.data?.total_reliable !== false;
  const taskStats = tasksQuery.data?.stats ?? {
    total: 0,
    extracting: 0,
    failed: 0,
    success: 0,
    queued: 0,
  };
  const loadingTasks = tasksQuery.isFetching;
  const { refetch: refetchTasks } = tasksQuery;
  const taskError = tasksQuery.isError
    ? getAidpErrorMessage(
        tasksQuery.error,
        t,
        t("aidpKnowledge.detailTasksLoadFailed")
      )
    : undefined;

  // The detail follows the same ``file_uuid`` row that polling refreshes, so a
  // running task's stage list updates without a second request. A snapshot is
  // kept only for the case where the row moves off the current page.
  const liveDetailTask = useMemo(() => {
    if (!detailTask) return null;
    if (!detailTask.file_uuid) return detailTask;
    return (
      tasks.find((row) => row.file_uuid === detailTask.file_uuid) ?? detailTask
    );
  }, [detailTask, tasks]);
  const selectedRetries = useMemo(() => {
    const selected = new Set(selectedTaskKeys.map(String));
    return tasks
      .filter(
        (task) =>
          Boolean(task.file_uuid) &&
          selected.has(task.file_uuid) &&
          taskStatusMeta(task.status).kind === "failed"
      )
      .map((task) => ({
        file_uuid: task.file_uuid,
        only_retry_graph: taskStatusMeta(task.status).code === 5,
      }));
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

  const buildRetryFailure = useCallback(
    (
      result: Awaited<ReturnType<typeof aidpKnowledgeService.retryUploadTasks>>
    ) => {
      const first = result.failed_list[0];
      const reason =
        (i18n.language.startsWith("zh")
          ? first?.reason_zh || first?.reason_en
          : first?.reason_en || first?.reason_zh) ||
        first?.message ||
        first?.reason ||
        t("aidpKnowledge.retryTaskFailed");
      const code = first?.error_code ?? first?.code;
      return code ? new ApiError(code, reason) : new Error(reason);
    },
    [i18n.language, t]
  );

  const handleRetry = useCallback(
    async (task: AidpDocumentItem) => {
      if (!task.file_uuid) return;
      setRetryingFileUuid(task.file_uuid);
      const onlyRetryGraph = taskStatusMeta(task.status).code === 5;
      try {
        const result = await aidpKnowledgeService.retryUploadTasks(
          knowledgeBaseId,
          [
            {
              file_uuid: task.file_uuid,
              only_retry_graph: onlyRetryGraph,
            },
          ]
        );
        if (result.summary.failed > 0) throw buildRetryFailure(result);
        message.success(t("aidpKnowledge.retryTaskSuccess"));
        setDetailState(null);
        setSelectedTaskKeys((current) =>
          current.filter((key) => String(key) !== task.file_uuid)
        );
        void refreshTasks();
      } catch (error) {
        log.error("Failed to retry AIDP upload task:", {
          id: knowledgeBaseId,
          fileUuid: task.file_uuid,
          error,
        });
        message.error(
          getAidpErrorMessage(error, t, t("aidpKnowledge.retryTaskFailed"))
        );
      } finally {
        setRetryingFileUuid(null);
      }
    },
    [buildRetryFailure, knowledgeBaseId, message, refreshTasks, t]
  );

  const handleBatchRetry = useCallback(async () => {
    if (!canEdit || !selectedRetries.length) return;
    setBatchRetrying(true);
    try {
      const result = await aidpKnowledgeService.retryUploadTasks(
        knowledgeBaseId,
        selectedRetries
      );
      if (result.summary.failed > 0) throw buildRetryFailure(result);
      message.success(t("aidpKnowledge.retryTaskSuccess"));
      setSelectedTaskKeys([]);
      setDetailState(null);
    } catch (error) {
      log.error("Failed to retry selected AIDP upload tasks:", {
        id: knowledgeBaseId,
        fileUuids: selectedRetries.map((task) => task.file_uuid),
        error,
      });
      message.error(
        getAidpErrorMessage(error, t, t("aidpKnowledge.retryTaskFailed"))
      );
    } finally {
      void refreshTasks();
      setBatchRetrying(false);
    }
  }, [
    buildRetryFailure,
    canEdit,
    knowledgeBaseId,
    message,
    refreshTasks,
    selectedRetries,
    t,
  ]);

  const taskStatusOptions = [
    { value: 0, label: t("aidpKnowledge.taskAll") },
    ...TASK_STATUS_FILTERS.map(({ value, labelKey }) => ({
      value,
      label: t(value === 4 ? "aidpKnowledge.taskUploadFilter" : labelKey),
    })),
  ];

  const renderTaskStatus = (record: AidpDocumentItem) => {
    const meta = taskStatusMeta(record.status);
    const progress = estimateTaskProgress(
      record,
      buildTaskDetailStages(record)
    );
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
      ellipsis: true,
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
      ellipsis: true,
      render: (value?: string) => formatFailureTaskDateTime(value),
    },
    {
      title: t("aidpKnowledge.detailUploadTime"),
      dataIndex: "created_at",
      key: "uploaded_at",
      width: 164,
      ellipsis: true,
      render: (value?: string) => formatFailureTaskDateTime(value),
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
      filters: taskStatusOptions.map(({ value, label }) => ({
        text: label,
        value,
      })),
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
                disabled={batchRetrying || retryingFileUuid !== null}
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
              <Tooltip title={t("aidpKnowledge.taskRetention", { days: 30 })}>
                <span className="inline-flex shrink-0 cursor-help items-center gap-1 text-gray-500">
                  {t("aidpKnowledge.taskStatusSummary", { days: 30 })}
                  <InfoCircleOutlined />
                </span>
              </Tooltip>
              <span className="text-gray-300">·</span>
              <span className="whitespace-nowrap">
                {t("aidpKnowledge.taskStatTotal", {
                  count: taskStats.total,
                })}
              </span>
              <span className="text-gray-300">·</span>
              <span className="inline-flex items-center gap-1 whitespace-nowrap">
                <i className="h-2 w-2 rounded-full bg-blue-500" />
                {t("aidpKnowledge.taskStatExtracting", {
                  count: taskStats.extracting,
                })}
              </span>
              <span className="text-gray-300">·</span>
              <span className="inline-flex items-center gap-1 whitespace-nowrap">
                <i className="h-2 w-2 rounded-full bg-red-500" />
                {t("aidpKnowledge.taskStatFailed", {
                  count: taskStats.failed,
                })}
              </span>
              <span className="text-gray-300">·</span>
              <span className="inline-flex items-center gap-1 whitespace-nowrap">
                <i className="h-2 w-2 rounded-full bg-green-500" />
                {t("aidpKnowledge.taskStatSuccess", {
                  count: taskStats.success,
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
                onClick={() => void handleBatchRetry()}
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

      <AidpTaskProgressDrawer
        key={liveDetailTask?.file_uuid ?? "closed"}
        task={liveDetailTask}
        canEdit={canEdit}
        retrying={retryingFileUuid !== null || batchRetrying}
        onRetry={handleRetry}
        onClose={() => setDetailState(null)}
      />
    </>
  );
};

export default AidpKnowledgeTasksTab;
