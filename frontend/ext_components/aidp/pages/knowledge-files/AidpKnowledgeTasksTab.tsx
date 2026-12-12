// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  Alert,
  App,
  Button,
  Drawer,
  Empty,
  Input,
  Spin,
  Table,
  Tooltip,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  CloseOutlined,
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
import { useAidpUploadTaskArchive } from "@/ext_components/aidp/pages/knowledge-files/hooks/useAidpUploadTaskArchive";
import AidpPagination from "@/ext_components/aidp/shared/components/AidpPagination";
import AidpResizableTitle from "@/ext_components/aidp/pages/knowledge-list/AidpResizableTitle";
import {
  AIDP_DETAIL_PAGE_SIZE,
  TASK_COLUMN_MIN_WIDTHS,
  formatDetailDateTime,
  formatFailureTaskDateTime,
  formatFileSize,
  parseAidpFailureReason,
  sumColumnWidths,
  withResizableHeaders,
} from "@/ext_components/aidp/pages/knowledge-files/utils/aidpKnowledgeDetailUtils";
import {
  buildRunningTimeline,
  buildTaskDetailStages,
  estimateTaskProgress,
  firstRunningStageName,
  formatTaskDuration,
  stageNameKey,
  taskStatusMeta,
} from "@/ext_components/aidp/pages/knowledge-files/utils/aidpTaskProgress";

type TaskFilter = 0 | 1 | 2 | 3 | 4 | 5;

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

const statusDotClass = (
  kind: ReturnType<typeof taskStatusMeta>["kind"]
): string => {
  if (kind === "success") return "bg-green-500";
  if (kind === "failed") return "bg-red-500";
  if (kind === "queued") return "bg-gray-400";
  return "bg-blue-500";
};

const progressBarClass = (
  kind: ReturnType<typeof taskStatusMeta>["kind"]
): string => {
  if (kind === "success") return "bg-green-500";
  if (kind === "failed") return "bg-red-500";
  if (kind === "queued") return "bg-gray-400";
  return "bg-blue-500";
};

const stageBarClass = (status: string | null): string => {
  const token = (status ?? "").trim().toUpperCase();
  if (token === "FAILED") return "bg-red-400";
  if (token === "COMPLETED") return "bg-green-400";
  if (token === "RUNNING") return "bg-blue-400";
  return "bg-gray-300";
};

/**
 * "Upload tasks" tab of the AIDP knowledge base detail view.
 *
 * The UCD list keeps the status, the whole-file estimate and the per-row
 * actions in one cell: the stage name after "extracting" is only a status
 * description, never the percentage shown by the bar. The shared detail
 * drawer uses one layout for running, success and failed tasks. Running tasks
 * may place History stages on a real time axis; terminal tasks never do,
 * because AIDP's Archive has no per-stage start/end times.
 */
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
  const detailMeta = liveDetailTask
    ? taskStatusMeta(liveDetailTask.status)
    : null;
  const detailIsRunning = detailMeta?.kind === "running";
  const detailTerminal =
    detailMeta?.kind === "success" || detailMeta?.kind === "failed";
  const archiveQuery = useAidpUploadTaskArchive(
    knowledgeBaseId,
    liveDetailTask?.file_uuid,
    Boolean(detailTask) && detailTerminal
  );
  // Ignore a cached archive while the query is refreshing: after a retry the
  // previous attempt's archive must not be shown as the new attempt's result.
  const archive =
    detailTerminal && !archiveQuery.isFetching && !archiveQuery.isError
      ? archiveQuery.data
      : undefined;
  const detailStages = useMemo(
    () => buildTaskDetailStages(liveDetailTask?.stages, archive ?? null),
    [archive, liveDetailTask]
  );
  const runningTimeline = useMemo(
    () => (detailIsRunning ? buildRunningTimeline(detailStages) : null),
    [detailIsRunning, detailStages]
  );
  const timelineByName = useMemo(
    () =>
      new Map(
        (runningTimeline?.stages ?? []).map((item) => [item.stage.name, item])
      ),
    [runningTimeline]
  );
  const detailProgress = estimateTaskProgress(liveDetailTask);
  const detailProgressMeta = detailMeta ?? {
    kind: "unknown" as const,
  };
  const archiveFailure = parseAidpFailureReason(
    archive?.extraction_failure_reason
  );
  const historyFailure = parseAidpFailureReason(
    liveDetailTask?.extraction_failure_reason || liveDetailTask?.reason
  );
  // A JSON-looking raw value without a readable message is not a usable
  // reason (for example ``{"error_code": 1}``); fall back to the History text
  // instead of showing raw JSON to the user.
  const archiveRaw = archiveFailure?.raw?.trim();
  const archiveReasonUsable = Boolean(
    archiveFailure?.message ||
    (archiveRaw && !archiveRaw.startsWith("{") && !archiveRaw.startsWith("["))
  );
  const failureReason = archiveReasonUsable ? archiveFailure : historyFailure;
  const archiveError =
    detailTerminal && archiveQuery.isError
      ? getAidpErrorMessage(
          archiveQuery.error,
          t,
          t("aidpKnowledge.taskArchiveUnavailable")
        )
      : undefined;
  const totalDuration = formatTaskDuration(
    detailIsRunning ? runningTimeline?.totalDuration : archive?.total_duration
  );
  const totalStartSeconds = detailIsRunning
    ? runningTimeline?.startSeconds
    : archive?.first_upload_time;
  const totalEndSeconds = detailIsRunning
    ? runningTimeline?.endSeconds
    : archive?.archived_at;
  const formatEpoch = (value: unknown): string | null =>
    typeof value === "number" && Number.isFinite(value) && value > 0
      ? formatFailureTaskDateTime(value)
      : null;
  const totalStartLabel = formatEpoch(totalStartSeconds);
  const totalEndLabel = formatEpoch(totalEndSeconds);

  const selectedRetries = useMemo(() => {
    const selected = new Set(selectedTaskKeys.map(String));
    return tasks
      .filter(
        (task) =>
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
      void refreshTasks();
    } catch (error) {
      log.error("Failed to retry selected AIDP upload tasks:", {
        id: knowledgeBaseId,
        fileUuids: selectedRetries.map((task) => task.file_uuid),
        error,
      });
      message.error(
        getAidpErrorMessage(error, t, t("aidpKnowledge.retryTaskFailed"))
      );
      void refreshTasks();
    } finally {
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
    { value: 1, label: t("aidpKnowledge.taskSuccess") },
    { value: 2, label: t("aidpKnowledge.taskExtracting") },
    { value: 3, label: t("aidpKnowledge.taskFailed") },
    { value: 4, label: t("aidpKnowledge.taskQueued") },
    { value: 5, label: t("aidpKnowledge.taskGraphFailed") },
  ];

  const stageLabel = (name: string) => {
    const key = stageNameKey(name);
    return key ? t(key) : name;
  };

  const renderTaskStatus = (record: AidpDocumentItem) => {
    const meta = taskStatusMeta(record.status);
    const estimate = estimateTaskProgress(record);
    const runningStageName = firstRunningStageName(record.stages);
    const label = meta.labelKey ? t(meta.labelKey) : (record.status ?? UNKNOWN);
    const retryable = meta.kind === "failed";
    const showEstimate = estimate !== null && meta.kind !== "queued";
    return (
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
        <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-gray-700">
          <i
            className={`h-2 w-2 shrink-0 rounded-full ${statusDotClass(
              meta.kind
            )}`}
          />
          <span>{label}</span>
          {meta.kind === "running" && runningStageName && (
            <span className="text-gray-500">
              : {stageLabel(runningStageName)}
            </span>
          )}
        </span>
        {showEstimate && (
          <Tooltip title={t("aidpKnowledge.taskProgressEstimateHint")}>
            <span className="inline-flex cursor-help items-center gap-1.5 whitespace-nowrap">
              {meta.kind !== "failed" && (
                <span className="h-1.5 w-20 overflow-hidden rounded-full bg-gray-200">
                  <span
                    className={`block h-full rounded-full ${progressBarClass(
                      meta.kind
                    )}`}
                    style={{ width: `${estimate}%` }}
                  />
                </span>
              )}
              <span className="text-xs text-gray-700">{estimate}%</span>
              <span className="text-[11px] text-gray-400">
                {t("aidpKnowledge.taskProgressEstimateShort")}
              </span>
            </span>
          </Tooltip>
        )}
        {estimate === null && meta.kind !== "queued" && (
          <span className="whitespace-nowrap text-xs text-gray-500">
            {t("aidpKnowledge.taskProgressUnavailable")}
          </span>
        )}
        <Button
          type="link"
          size="small"
          className="px-0"
          onClick={() => setDetailState({ knowledgeBaseId, task: record })}
        >
          {t("aidpKnowledge.taskDetails")}
        </Button>
        {canEdit && retryable && (
          <Button
            type="link"
            size="small"
            className="px-0"
            loading={retryingFileUuid === record.file_uuid}
            onClick={() => void handleRetry(record)}
          >
            {t("aidpKnowledge.retryTask")}
          </Button>
        )}
      </div>
    );
  };

  const baseTaskColumns: ColumnsType<AidpDocumentItem> = [
    {
      title: t("aidpKnowledge.detailFileName"),
      dataIndex: "file_name",
      key: "file_name",
      fixed: "left",
      width: 280,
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
      width: 140,
      ellipsis: true,
      render: (value?: string) => formatDetailDateTime(value),
    },
    {
      title: t("aidpKnowledge.detailUploadTime"),
      dataIndex: "created_at",
      key: "uploaded_at",
      width: 140,
      ellipsis: true,
      render: (value?: string) => formatDetailDateTime(value),
    },
    {
      title: (
        <span className="inline-flex items-center gap-1 whitespace-nowrap">
          {t("aidpKnowledge.detailTaskStatus")}
          <Tooltip title={t("aidpKnowledge.taskProgressEstimateHint")}>
            <InfoCircleOutlined className="text-gray-400" />
          </Tooltip>
        </span>
      ),
      dataIndex: "status",
      key: "status",
      width: 340,
      filters: taskStatusOptions.map(({ value, label }) => ({
        text: label,
        value,
      })),
      filterMultiple: false,
      filteredValue: [taskStatus],
      render: (_status: AidpDocumentItem["status"], record: AidpDocumentItem) =>
        renderTaskStatus(record),
    },
  ];
  const taskColumns = withResizableHeaders(
    baseTaskColumns,
    taskColumnWidths,
    TASK_COLUMN_MIN_WIDTHS,
    setTaskColumnWidths
  );

  const descriptionValue = (value: unknown): string => {
    if (value === undefined || value === null || value === "") return UNKNOWN;
    if (typeof value === "boolean")
      return value ? t("common.yes") : t("common.no");
    return String(value);
  };

  const detailStatusLabel = detailMeta?.labelKey
    ? t(detailMeta.labelKey)
    : (liveDetailTask?.status ?? UNKNOWN);

  const renderStagePercent = (percent: number | null) =>
    percent === null
      ? t("aidpKnowledge.taskProgressUnavailable")
      : t("aidpKnowledge.taskStageProgressInline", { percent });

  const renderTotalRange = () =>
    totalStartLabel && totalEndLabel ? (
      <div className="ml-28 mt-1 flex items-center justify-between gap-3 text-[11px] leading-4 text-gray-400">
        <span>{totalStartLabel}</span>
        <span>{totalEndLabel}</span>
      </div>
    ) : null;

  return (
    <>
      <section className="flex min-h-[360px] flex-1 shrink-0 flex-col bg-white">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-3">
            <Input
              allowClear
              prefix={<SearchOutlined className="text-gray-400" />}
              value={taskKeyword}
              onChange={(event) => setTaskKeyword(event.target.value)}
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
              <span className="text-gray-300">·</span>
              <span className="inline-flex items-center gap-1 whitespace-nowrap">
                <i className="h-2 w-2 rounded-full bg-gray-400" />
                {t("aidpKnowledge.taskStatQueued", {
                  count: taskStats.queued,
                })}
              </span>
            </div>
          </div>
          <div className="ml-auto flex shrink-0 items-center gap-2">
            {canEdit && (
              <Button
                data-testid="task-batch-retry"
                disabled={!selectedRetries.length}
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
            columns={taskColumns}
            dataSource={tasks}
            loading={loadingTasks}
            rowSelection={
              canEdit
                ? {
                    selectedRowKeys: selectedTaskKeys,
                    onChange: (keys) => setSelectedTaskKeys(keys),
                    getCheckboxProps: (record) => ({
                      disabled: taskStatusMeta(record.status).kind !== "failed",
                    }),
                  }
                : undefined
            }
            onChange={(_pagination, filters) => {
              const selectedStatus = filters.status?.[0];
              const nextStatus =
                typeof selectedStatus === "number" &&
                selectedStatus >= 1 &&
                selectedStatus <= 5
                  ? (selectedStatus as TaskFilter)
                  : 0;
              setTaskStatus(nextStatus);
              setSelectedTaskKeys([]);
              setTaskParams((current) => ({ ...current, page: 1 }));
            }}
            pagination={false}
            components={{
              header: { cell: AidpResizableTitle },
            }}
            scroll={{ x: sumColumnWidths(taskColumns) }}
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

      <Drawer
        title={
          <div className="flex w-full items-center justify-between">
            <span className="text-xl font-medium leading-7">
              {t("aidpKnowledge.taskDetails")}
            </span>
            <Button
              type="text"
              size="small"
              aria-label={t("common.close")}
              icon={<CloseOutlined />}
              onClick={() => setDetailState(null)}
            />
          </div>
        }
        closable={false}
        open={Boolean(detailTask)}
        onClose={() => setDetailState(null)}
        size={640}
      >
        {liveDetailTask && (
          <div className="space-y-4">
            <div className="space-y-1">
              <div className="break-words text-sm font-medium leading-5 text-gray-900">
                {liveDetailTask.file_name || UNKNOWN}
              </div>
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs leading-5 text-gray-500">
                <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                  <i
                    className={`h-2 w-2 shrink-0 rounded-full ${statusDotClass(
                      detailMeta?.kind ?? "unknown"
                    )}`}
                  />
                  {detailStatusLabel}
                </span>
                <span className="text-gray-300">·</span>
                <span>
                  {t("aidpKnowledge.detailTaskUpdatedAt")}{" "}
                  {formatFailureTaskDateTime(liveDetailTask.updated_at)}
                </span>
              </div>
            </div>

            {detailMeta?.kind === "failed" && (
              <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2">
                <div className="flex items-start gap-2">
                  <i className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-red-500" />
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-baseline gap-x-2 text-xs leading-5 text-red-700">
                      <span className="font-medium">
                        {t("aidpKnowledge.detailErrorCode")}:
                      </span>
                      <span className="break-all">
                        {descriptionValue(failureReason?.code)}
                      </span>
                    </div>
                    <div className="text-xs leading-5 text-red-700">
                      <span className="font-medium">
                        {t("aidpKnowledge.detailFailureReason")}:
                      </span>{" "}
                      <span className="whitespace-pre-wrap break-words">
                        {descriptionValue(
                          failureReason?.message ?? failureReason?.raw
                        )}
                      </span>
                    </div>
                    {canEdit && (
                      <Button
                        size="small"
                        className="mt-1"
                        loading={retryingFileUuid === liveDetailTask.file_uuid}
                        onClick={() => void handleRetry(liveDetailTask)}
                      >
                        {t("aidpKnowledge.retryTask")}
                      </Button>
                    )}
                  </div>
                </div>
              </div>
            )}

            <div className="space-y-2">
              <div className="flex items-center justify-between gap-3">
                <span className="text-sm font-medium text-gray-900">
                  {t("aidpKnowledge.taskStageSection")}
                </span>
                {detailTerminal && archiveQuery.isFetching && (
                  <Spin size="small" />
                )}
              </div>
              {archiveError && (
                <Alert
                  type="warning"
                  showIcon
                  title={t("aidpKnowledge.taskArchiveUnavailable")}
                  description={archiveError}
                />
              )}
              {detailTerminal && archiveQuery.isError && (
                <Button
                  size="small"
                  onClick={() => void archiveQuery.refetch()}
                >
                  {t("aidpKnowledge.taskArchiveRetry")}
                </Button>
              )}

              <div className="rounded-md bg-gray-50 px-3 py-2">
                <div className="flex items-center gap-3">
                  <div className="w-28 shrink-0">
                    <div className="text-sm text-gray-900">
                      {t("aidpKnowledge.taskTotalTask")}
                    </div>
                    <div className="text-xs text-gray-500">
                      {renderStagePercent(detailProgress)}
                    </div>
                  </div>
                  <div className="h-2 flex-1 overflow-hidden rounded-full bg-gray-200">
                    <span
                      className={`block h-full rounded-full ${progressBarClass(
                        detailProgressMeta.kind
                      )}`}
                      style={{ width: `${detailProgress ?? 0}%` }}
                    />
                  </div>
                  <div className="w-20 shrink-0 text-right text-xs text-gray-600">
                    {totalDuration ?? UNKNOWN}
                  </div>
                </div>
                {renderTotalRange()}
              </div>

              {detailStages.length === 0 ? (
                <div className="py-2 text-sm leading-5 text-gray-500">
                  {t("aidpKnowledge.taskStageEmpty")}
                </div>
              ) : (
                <div className="divide-y divide-gray-100">
                  {detailStages.map((stage) => {
                    const timelineStage = timelineByName.get(stage.name);
                    const durationSeconds = detailIsRunning
                      ? (timelineStage?.durationSeconds ?? null)
                      : stage.duration;
                    const durationLabel = formatTaskDuration(durationSeconds);
                    return (
                      <div
                        key={stage.name}
                        data-testid={
                          detailIsRunning
                            ? "task-stage-timeline"
                            : "task-stage-progress"
                        }
                        className="flex items-center gap-3 py-1.5"
                      >
                        <div className="w-28 shrink-0">
                          <div className="break-words text-sm text-gray-900">
                            {stageLabel(stage.name)}
                          </div>
                          <div className="text-xs text-gray-500">
                            {renderStagePercent(stage.percent)}
                          </div>
                        </div>
                        <div className="relative h-2 flex-1 overflow-hidden rounded-full bg-gray-100">
                          {detailIsRunning ? (
                            timelineStage && timelineStage.widthPercent > 0 ? (
                              <span
                                className={`absolute top-0 h-full rounded-full ${stageBarClass(
                                  stage.status
                                )}`}
                                style={{
                                  left: `${timelineStage.leftPercent}%`,
                                  width: `${Math.max(
                                    timelineStage.widthPercent,
                                    0.5
                                  )}%`,
                                }}
                              />
                            ) : null
                          ) : (
                            <span
                              className={`block h-full rounded-full ${stageBarClass(
                                stage.status
                              )}`}
                              style={{ width: `${stage.percent ?? 0}%` }}
                            />
                          )}
                        </div>
                        <div className="w-20 shrink-0 text-right text-xs text-gray-600">
                          {durationLabel ?? ""}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        )}
      </Drawer>
    </>
  );
};

export default AidpKnowledgeTasksTab;
