// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { Alert, Button, Drawer, Table, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import { QuestionCircleOutlined } from "@ant-design/icons";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import UploadFileIcon from "@/components/upload-center/UploadFileIcon";
import type { AidpDocumentItem } from "@/ext_components/aidp/shared/types/management";
import {
  formatFailureTaskDateTime,
  formatFileSize,
  parseAidpFailureReason,
} from "./utils/aidpKnowledgeDetailUtils";
import {
  buildTaskProgress,
  isTaskRunning,
  formatTaskDuration,
  stageNameKey,
  type AidpTaskDetailStage,
} from "./utils/aidpTaskProgress";
import styles from "./AidpTaskProgress.module.css";

interface Props {
  knowledgeBaseId: string;
  task: AidpDocumentItem;
  onFinished: () => void;
  graphEnabled: boolean;
  canEdit: boolean;
  retrying: boolean;
  onRetry: (task: AidpDocumentItem) => Promise<void>;
  onClose: () => void;
}

const stageLabels = {
  waiting: "aidpKnowledge.taskStageWaiting",
  running: "aidpKnowledge.taskStageRunning",
  success: "aidpKnowledge.taskStageDone",
  failed: "aidpKnowledge.taskStageFailed",
};

function stageName(name: string, t: TFunction) {
  const key = stageNameKey(name);
  return key ? t(key) : name;
}

function activityText(
  { meta, stages }: ReturnType<typeof buildTaskProgress>,
  t: TFunction
) {
  if (meta.code === 4) return t("aidpKnowledge.taskInQueue");
  if (meta.kind === "success") return t("aidpKnowledge.taskIngested");
  if (meta.kind === "failed") {
    const failed = stages.filter((stage) => stage.state === "failed").length;
    return failed ? t("aidpKnowledge.taskFailureCount", { failed }) : null;
  }
  if (meta.kind !== "running") return null;
  // OCR may still report RUNNING at 100% when the next step is active.
  const active =
    stages.findLast(
      (stage) => stage.state === "running" && stage.percent !== 100
    ) ?? stages.findLast((stage) => stage.state === "running");
  if (!active) {
    const next = stages.find((stage) => stage.state === "waiting");
    if (!next) return t("aidpKnowledge.taskFinalizing");
    if (next === stages[0]) return t("aidpKnowledge.taskPreparing");
    return t("aidpKnowledge.taskWaitingFor", {
      stage: stageName(next.name, t),
    });
  }
  const { name, current, total, percent } = active;
  const stage = stageName(name, t);
  if (percent === 100) return t("aidpKnowledge.taskStageFinishing", { stage });
  if (current !== null && total !== null) {
    if (name === "ocr")
      return t("aidpKnowledge.taskOcrCount", { current, total });
    if (name === "embedding")
      return t("aidpKnowledge.taskEmbeddingCount", { current, total });
    if (name === "graph")
      return t("aidpKnowledge.taskGraphCount", { current, total });
  }
  return t("aidpKnowledge.taskWorkingOn", { stage });
}

function ProgressBar({
  running = false,
  value,
  label,
}: {
  running?: boolean;
  value: number | null;
  label: string;
}) {
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={value ?? undefined}
      className={styles.track}
    >
      <span
        className={running && value === null ? styles.indeterminate : undefined}
        style={
          running && value === null ? undefined : { width: (value ?? 0) + "%" }
        }
      />
    </div>
  );
}

export default function AidpTaskProgressDrawer({
  knowledgeBaseId,
  task: initialTask,
  onFinished,
  graphEnabled,
  canEdit,
  retrying,
  onClose,
  onRetry,
}: Props) {
  const { t } = useTranslation();
  const scope = useAidpQueryScope();
  const { file_uuid: uuid } = initialTask;
  const { data, isError } = useQuery({
    queryKey: [...scope.key, "upload-task-progress", knowledgeBaseId, uuid],
    enabled: scope.enabled && !!uuid,
    queryFn: ({ signal }) =>
      aidpKnowledgeService.getUploadTaskProgress(knowledgeBaseId, uuid, signal),
    refetchInterval: ({ state }) =>
      isTaskRunning(state.data?.status ?? initialTask.status) ? 5_000 : false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    gcTime: 0,
    retry: false,
  });
  // Progress omits the upload timestamp. Keep it from the History row.
  const task = data
    ? {
        ...initialTask,
        ...data,
        created_at: initialTask.created_at ?? data.created_at,
      }
    : initialTask;
  const progress = buildTaskProgress(task, graphEnabled);
  const { meta, stages, percent } = progress;
  const finished =
    isTaskRunning(initialTask.status) &&
    (meta.kind === "success" || meta.kind === "failed");
  useEffect(() => {
    if (finished) onFinished();
  }, [finished, onFinished]);

  const done = stages.filter((stage) => stage.state === "success").length;
  const failure = parseAidpFailureReason(
    task.extraction_failure_reason || task.reason
  );
  const filename = task.original_file_name || task.file_name;
  const overall = t("aidpKnowledge.taskOverall");
  const columns: ColumnsType<AidpTaskDetailStage> = [
    {
      title: t("aidpKnowledge.taskStageLabel"),
      dataIndex: "name",
      width: "21%",
      render: (name: string) => stageName(name, t),
    },
    {
      title: t("aidpKnowledge.detailTaskStatus"),
      key: "status",
      width: "21%",
      render: (_, stage) => (
        <span className={styles.statusLabel} data-state={stage.state}>
          {t(
            stage.state === "running" && stage.percent === 100
              ? "aidpKnowledge.taskFinishing"
              : stageLabels[stage.state]
          )}
        </span>
      ),
    },
    {
      title: t("aidpKnowledge.taskStageProgress"),
      key: "progress",
      render: (_, stage) => (
        <div className={styles.progressLane} data-state={stage.state}>
          <ProgressBar
            running={stage.state === "running"}
            value={stage.percent}
            label={stageName(stage.name, t)}
          />
          <span>{stage.percent === null ? "—" : stage.percent + "%"}</span>
        </div>
      ),
    },
    {
      title: (
        <span className={styles.durationTitle}>
          {t("aidpKnowledge.taskStageDuration")}
          <Tooltip title={t("aidpKnowledge.taskDurationHelp")}>
            <QuestionCircleOutlined
              tabIndex={0}
              aria-label={t("aidpKnowledge.taskDurationHelp")}
            />
          </Tooltip>
        </span>
      ),
      dataIndex: "duration",
      align: "right",
      width: "19%",
      render: (duration: number | null) => formatTaskDuration(duration) ?? "--",
    },
  ];
  return (
    <Drawer
      open
      size={760}
      onClose={onClose}
      title={t("aidpKnowledge.taskDrawerTitle")}
    >
      {isError && (
        <Alert
          type="warning"
          showIcon
          title={t("aidpKnowledge.taskProgressUnavailable")}
        />
      )}
      <div className={styles.file}>
        <UploadFileIcon />
        <div>
          <div className={styles.fileName}>{filename}</div>
          <div className={styles.fileMeta}>
            <span>{formatFileSize(task.file_size)}</span>
            <span>
              {t("aidpKnowledge.detailUploadTime")}{" "}
              {formatFailureTaskDateTime(
                task.created_at ?? task.first_upload_time
              )}
            </span>
          </div>
        </div>
      </div>
      <section className={styles.summary} data-state={meta.color}>
        <div className={styles.statusLine}>
          <h3>{overall}</h3>
          <span className={styles.statusLabel}>
            {meta.labelKey ? t(meta.labelKey) : task.status}
          </span>
          <strong>{percent === null ? "--" : percent + "%"}</strong>
        </div>
        <ProgressBar value={percent} label={overall} />
        <div className={styles.activity}>
          <span>{activityText(progress, t)}</span>
          <span>
            {t("aidpKnowledge.taskElapsed")}{" "}
            {formatTaskDuration(task.total_duration) ?? "--"}
          </span>
        </div>
      </section>
      <div className={styles.sectionTitle}>
        <h3>{t("aidpKnowledge.taskStages")}</h3>
        <span>
          {t("aidpKnowledge.taskCompletedCount", {
            done,
            total: stages.length,
          })}
        </span>
      </div>
      <Table<AidpTaskDetailStage>
        className={styles.detailTable}
        pagination={false}
        rowKey="name"
        dataSource={stages}
        columns={columns}
        tableLayout="fixed"
      />
      {meta.kind === "failed" && (
        <Alert
          type="error"
          showIcon
          className={styles.failure}
          title={
            <>
              {t("aidpKnowledge.detailFailureReason")}{" "}
              <span>{failure?.message ?? failure?.raw ?? "--"}</span>
            </>
          }
          description={
            <>
              {t("aidpKnowledge.detailErrorCode")}{" "}
              <span>{failure?.code ?? task.error_code ?? "--"}</span>
            </>
          }
          action={
            canEdit && task.file_uuid ? (
              <Button loading={retrying} onClick={() => void onRetry(task)}>
                {t("aidpKnowledge.retryTask")}
              </Button>
            ) : undefined
          }
        />
      )}
    </Drawer>
  );
}
