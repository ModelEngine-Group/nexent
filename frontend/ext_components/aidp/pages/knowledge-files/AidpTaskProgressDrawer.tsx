// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button, Drawer } from "antd";
import { CloseOutlined, DownOutlined, RightOutlined } from "@ant-design/icons";
import type { AidpDocumentItem } from "@/ext_components/aidp/shared/types/management";
import {
  formatFailureTaskDateTime,
  parseAidpFailureReason,
} from "./utils/aidpKnowledgeDetailUtils";
import {
  buildTaskDetailStages,
  estimateTaskProgress,
  formatTaskDuration,
  positiveEpoch,
  stageNameKey,
  taskStatusMeta,
} from "./utils/aidpTaskProgress";
import styles from "./AidpTaskProgress.module.css";

interface Props {
  task: AidpDocumentItem | null;
  canEdit: boolean;
  retrying: boolean;
  onRetry: (task: AidpDocumentItem) => Promise<void>;
  onClose: () => void;
}

function timeRange(start: number | null, end: number | null) {
  if (!start) return "--";
  const from = formatFailureTaskDateTime(start);
  const to = end && end >= start ? formatFailureTaskDateTime(end) : "--";
  return from + " ~ " + to;
}

function ProgressCell({
  value,
  color,
  label,
  index = 0,
  count = 1,
}: {
  value: number | null;
  color: string;
  label: string;
  index?: number;
  count?: number;
}) {
  // Each stage occupies one equal slot in the overall progress bar.
  return (
    <div className={styles.progressLane} data-state={color}>
      <div
        className={styles.segment}
        style={{
          marginLeft: (index * 100) / count + "%",
          width: 100 / count + "%",
        }}
      >
        <div
          role="progressbar"
          aria-label={label}
          aria-valuenow={value ?? undefined}
          className={styles.track}
        >
          <span style={{ width: (value ?? 0) + "%" }} />
        </div>
        <span className={styles.percent}>
          {value === null ? "--" : value + "%"}
        </span>
      </div>
    </div>
  );
}

export default function AidpTaskProgressDrawer({
  task,
  canEdit,
  retrying,
  onClose,
  onRetry,
}: Props) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(true);
  if (!task) return null;
  const meta = taskStatusMeta(task.status);
  const stages = buildTaskDetailStages(task);
  const total = estimateTaskProgress(task, stages);
  const start =
    positiveEpoch(task.start_time) ??
    positiveEpoch(task.first_upload_time) ??
    stages.find((stage) => stage.startSeconds)?.startSeconds ??
    null;
  // AIDP sometimes sends finished_at before the graph step has settled.
  const end = meta.kind === "running" ? null : positiveEpoch(task.finished_at);
  const totalDuration =
    formatTaskDuration(task.total_duration) ??
    (start && end && end >= start ? formatTaskDuration(end - start) : null);
  const failure = parseAidpFailureReason(
    task.extraction_failure_reason || task.reason
  );
  const taskLabel = t("aidpKnowledge.taskTotalTask");
  return (
    <Drawer
      open
      size={1030}
      closable={false}
      onClose={onClose}
      title={
        <div className={styles.drawerTitle}>
          <span>{t("aidpKnowledge.taskDetails")}</span>
          <Button
            type="text"
            size="small"
            aria-label={t("common.close")}
            icon={<CloseOutlined />}
            onClick={onClose}
          />
        </div>
      }
    >
      <div className={styles.tableWrap}>
        <table className={styles.detailTable} aria-label={task.file_name}>
          <colgroup>
            <col className={styles.taskName} />
            <col />
            <col className={styles.duration} />
            <col className={styles.timeRange} />
          </colgroup>
          <thead>
            <tr>
              <th>{t("aidpKnowledge.taskStageLabel")}</th>
              <th>{t("aidpKnowledge.taskStageProgress")}</th>
              <th>{t("aidpKnowledge.taskStageDuration")}</th>
              <th>{t("aidpKnowledge.taskStageTimeRange")}</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>
                {stages.length ? (
                  <button
                    type="button"
                    className={styles.toggle}
                    aria-label={taskLabel}
                    aria-expanded={expanded}
                    onClick={() => setExpanded((value) => !value)}
                  >
                    {expanded ? (
                      <DownOutlined aria-hidden />
                    ) : (
                      <RightOutlined aria-hidden />
                    )}
                    {taskLabel}
                  </button>
                ) : (
                  <span className={styles.indent}>{taskLabel}</span>
                )}
              </td>
              <td>
                <ProgressCell
                  value={total}
                  color={meta.color}
                  label={taskLabel}
                />
              </td>
              <td>{totalDuration ?? "--"}</td>
              <td>{timeRange(start, end)}</td>
            </tr>
            {expanded &&
              stages.map((stage, index) => {
                const key = stageNameKey(stage.name);
                const name = key ? t(key) : stage.name;
                const color =
                  stage.status === "FAILED"
                    ? "failed"
                    : stage.status === "COMPLETED" || stage.percent === 100
                      ? "success"
                      : stage.status === "RUNNING" || stage.percent
                        ? "running"
                        : "waiting";
                return (
                  <tr key={stage.name}>
                    <td>
                      <span className={styles.indent}>{name}</span>
                    </td>
                    <td>
                      <ProgressCell
                        label={name}
                        value={stage.percent}
                        index={index}
                        count={stages.length}
                        color={color}
                      />
                    </td>
                    <td>{formatTaskDuration(stage.duration) ?? "--"}</td>
                    <td>{timeRange(stage.startSeconds, stage.endSeconds)}</td>
                  </tr>
                );
              })}
          </tbody>
        </table>
      </div>
      {stages.length === 0 && (
        <p className={styles.empty}>{t("aidpKnowledge.taskStageEmpty")}</p>
      )}
      {meta.kind === "failed" && (
        <div className={styles.failure}>
          <div>
            <div>
              {t("aidpKnowledge.detailErrorCode")}{" "}
              <span>{failure?.code ?? task.error_code ?? "--"}</span>
            </div>
            <div>
              {t("aidpKnowledge.detailFailureReason")}{" "}
              <span>{failure?.message ?? failure?.raw ?? "--"}</span>
            </div>
          </div>
          {canEdit && task.file_uuid && (
            <Button
              size="small"
              loading={retrying}
              onClick={() => void onRetry(task)}
            >
              {t("aidpKnowledge.retryTask")}
            </Button>
          )}
        </div>
      )}
    </Drawer>
  );
}
