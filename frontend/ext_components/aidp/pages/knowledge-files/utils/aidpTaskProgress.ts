// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpDocumentItem,
  AidpUploadTaskArchive,
  AidpUploadTaskStage,
} from "@/ext_components/aidp/shared/types/management";
import { statusCode } from "@/ext_components/aidp/pages/knowledge-files/utils/aidpKnowledgeDetailUtils";

export type AidpTaskStatusKind =
  | "success"
  | "running"
  | "failed"
  | "queued"
  | "unknown";

export interface AidpTaskStatusMeta {
  code: number | null;
  kind: AidpTaskStatusKind;
  /** Translation key for the status label; unknown statuses fall back to the raw value. */
  labelKey: string | null;
}

const STATUS_KEYS: Record<string, AidpTaskStatusMeta> = {
  COMPLETED: {
    code: 1,
    kind: "success",
    labelKey: "aidpKnowledge.taskSuccess",
  },
  SUCCESS: { code: 1, kind: "success", labelKey: "aidpKnowledge.taskSuccess" },
  EXTRACTING: {
    code: 2,
    kind: "running",
    labelKey: "aidpKnowledge.taskExtracting",
  },
  PROCESSING: {
    code: 2,
    kind: "running",
    labelKey: "aidpKnowledge.taskExtracting",
  },
  UPLOADING: {
    code: 4,
    kind: "running",
    labelKey: "aidpKnowledge.taskUploading",
  },
  QUEUED: { code: 4, kind: "queued", labelKey: "aidpKnowledge.taskQueued" },
  WAITING: { code: 4, kind: "queued", labelKey: "aidpKnowledge.taskQueued" },
  FAILED: { code: 3, kind: "failed", labelKey: "aidpKnowledge.taskFailed" },
  VECTOR_INGESTION_FAILED: {
    code: 3,
    kind: "failed",
    labelKey: "aidpKnowledge.taskFailed",
  },
  GRAPH_INGESTION_FAILED: {
    code: 5,
    kind: "failed",
    labelKey: "aidpKnowledge.taskGraphFailed",
  },
};

const STATUS_BY_CODE: Record<number, AidpTaskStatusMeta> = {
  1: { code: 1, kind: "success", labelKey: "aidpKnowledge.taskSuccess" },
  2: { code: 2, kind: "running", labelKey: "aidpKnowledge.taskExtracting" },
  3: { code: 3, kind: "failed", labelKey: "aidpKnowledge.taskFailed" },
  4: { code: 4, kind: "queued", labelKey: "aidpKnowledge.taskQueued" },
  5: { code: 5, kind: "failed", labelKey: "aidpKnowledge.taskGraphFailed" },
};

/**
 * Resolve a History status to its UI meaning.
 *
 * AIDP reports the same state either as an uppercase token or as the legacy
 * numeric code. ``UPLOADING`` shares numeric code 4 with the legacy "queued"
 * state but is an actively running stage, so the string token wins before the
 * numeric fallback: it must keep the tasks page polling and must not read as
 * "waiting".
 */
export const taskStatusMeta = (
  status: AidpDocumentItem["status"]
): AidpTaskStatusMeta => {
  if (typeof status === "string") {
    const token = status.trim().toUpperCase();
    if (STATUS_KEYS[token]) return STATUS_KEYS[token];
  }
  const code = statusCode(status);
  if (code !== null && STATUS_BY_CODE[code]) return STATUS_BY_CODE[code];
  return { code, kind: "unknown", labelKey: null };
};

/** Terminal states stop the tasks-page polling. */
export const isTaskTerminal = (status: AidpDocumentItem["status"]): boolean => {
  const kind = taskStatusMeta(status).kind;
  return kind === "success" || kind === "failed";
};

/** Anything AIDP has not settled yet keeps the 10s polling alive. */
export const isTaskRunning = (status: AidpDocumentItem["status"]): boolean =>
  taskStatusMeta(status).kind === "running";

const isStageObject = (stage: unknown): stage is AidpUploadTaskStage =>
  Boolean(stage) && typeof stage === "object" && !Array.isArray(stage);

const finiteNumber = (value: unknown): number | null => {
  if (typeof value === "number") {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === "string" && value.trim()) {
    const parsed = Number(value.trim());
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
};

/**
 * Return one stage's AIDP-reported percentage clamped to 0—100.
 *
 * ``progress_current``/``progress_total`` are deliberately ignored: AIDP
 * reports a completed chunker stage as ``0/0`` with an explicit
 * ``stage_progress_percent`` of 100, so dividing the counters would produce a
 * false 0 (or NaN) and contradict the upstream value.
 */
export const stageProgressPercent = (
  stage: AidpUploadTaskStage | null | undefined
): number | null => {
  if (!isStageObject(stage)) return null;
  const value = finiteNumber(stage.stage_progress_percent);
  if (value === null) return null;
  return Math.min(100, Math.max(0, value));
};

/** Whole-file estimate: the equal-weight mean of every stage AIDP returned. */
export const estimateTaskProgress = (
  task: Pick<AidpDocumentItem, "status" | "stages"> | null | undefined
): number | null => {
  if (!task) return null;
  if (taskStatusMeta(task.status).kind === "success") return 100;
  const stages = task.stages;
  if (!Array.isArray(stages) || stages.length === 0) return null;
  if (!stages.every(isStageObject)) return null;
  const percents = stages.map(stageProgressPercent);
  if (percents.some((value) => value === null)) return null;
  const total = (percents as number[]).reduce((sum, value) => sum + value, 0);
  return Math.round(total / percents.length);
};

/** A non-negative stage counter, or null when AIDP did not report one. */
export const stageCounterValue = (value: unknown): number | null => {
  const parsed = finiteNumber(value);
  if (parsed === null || parsed < 0) return null;
  return parsed;
};

const STAGE_NAME_KEYS: Record<string, string> = {
  ocr: "aidpKnowledge.taskStageOcr",
  chunker: "aidpKnowledge.taskStageChunker",
  embedding: "aidpKnowledge.taskStageEmbedding",
  vdb: "aidpKnowledge.taskStageVdb",
  graph: "aidpKnowledge.taskStageGraph",
};

/**
 * Translation key for a known AIDP stage name.
 *
 * Unknown stages keep their original name: the stage set is not closed by the
 * current contract, so the UI must never drop or rename a stage it does not
 * recognize.
 */
export const stageNameKey = (name: string): string | null =>
  STAGE_NAME_KEYS[name.trim().toLowerCase()] ?? null;

const STAGE_STATUS_KEYS: Record<string, string> = {
  COMPLETED: "aidpKnowledge.taskStageStatusCompleted",
  RUNNING: "aidpKnowledge.taskStageStatusRunning",
  PENDING: "aidpKnowledge.taskStageStatusPending",
  FAILED: "aidpKnowledge.taskStageStatusFailed",
};

/** Translation key for a known stage state; unknown states keep the raw token. */
export const stageStatusKey = (status: unknown): string | null => {
  if (typeof status !== "string") return null;
  return STAGE_STATUS_KEYS[status.trim().toUpperCase()] ?? null;
};

export interface AidpTaskDetailStage {
  name: string;
  /** Clamped percentage to render; Archive values win once loaded. */
  percent: number | null;
  status: string | null;
  current: number | null;
  total: number | null;
  /** Stage duration in seconds (Archive only). */
  duration: number | null;
  /** Real History stage start (epoch seconds), null when AIDP reports 0. */
  startSeconds: number | null;
  /** Real History stage end (epoch seconds), null while running or unknown. */
  endSeconds: number | null;
}

/**
 * Merge History stages with an optional Archive snapshot for the detail panel.
 *
 * History owns order, count and state; Archive contributes percentages and
 * durations for the same terminal file. Archive-only stages are appended so a
 * newer upstream stage set is never silently dropped.
 */
export const buildTaskDetailStages = (
  historyStages: unknown,
  archive?: AidpUploadTaskArchive | null
): AidpTaskDetailStage[] => {
  const stages = Array.isArray(historyStages)
    ? historyStages.filter(isStageObject)
    : [];
  const progresses = archive?.stage_progresses ?? {};
  const durations = archive?.stage_durations ?? {};
  const result: AidpTaskDetailStage[] = stages
    .map((stage) => {
      const name = String(stage.stage_name ?? "").trim();
      const archivePercent = finiteNumber(progresses[name]);
      const archiveDuration = finiteNumber(durations[name]);
      const start = finiteNumber(stage.start_time);
      const end = finiteNumber(stage.end_time);
      return {
        name,
        percent:
          archivePercent !== null
            ? Math.min(100, Math.max(0, archivePercent))
            : stageProgressPercent(stage),
        status:
          typeof stage.stage_status === "string" ? stage.stage_status : null,
        current: stageCounterValue(stage.progress_current),
        total: stageCounterValue(stage.progress_total),
        duration:
          archiveDuration !== null && archiveDuration >= 0
            ? archiveDuration
            : null,
        startSeconds: start !== null && start > 0 ? start : null,
        endSeconds: end !== null && end > 0 ? end : null,
      };
    })
    .filter((stage) => stage.name);
  const known = new Set(result.map((stage) => stage.name));
  const extraNames = new Set([
    ...Object.keys(progresses),
    ...Object.keys(durations),
  ]);
  for (const name of extraNames) {
    const trimmed = name.trim();
    if (!trimmed || known.has(trimmed)) continue;
    const archivePercent = finiteNumber(progresses[name]);
    const archiveDuration = finiteNumber(durations[name]);
    result.push({
      name: trimmed,
      percent:
        archivePercent !== null
          ? Math.min(100, Math.max(0, archivePercent))
          : null,
      status: null,
      current: null,
      total: null,
      duration:
        archiveDuration !== null && archiveDuration >= 0
          ? archiveDuration
          : null,
      startSeconds: null,
      endSeconds: null,
    });
  }
  return result;
};

/** Name of the stage AIDP currently reports as running, if any. */
export const firstRunningStageName = (stages: unknown): string | null => {
  if (!Array.isArray(stages)) return null;
  const running = stages.filter(isStageObject).find(
    (stage) =>
      String(stage.stage_status ?? "")
        .trim()
        .toUpperCase() === "RUNNING"
  );
  const name = running ? String(running.stage_name ?? "").trim() : "";
  return name || null;
};

export interface AidpTimelineStage {
  stage: AidpTaskDetailStage;
  leftPercent: number;
  widthPercent: number;
  durationSeconds: number;
}

export interface AidpRunningTimeline {
  startSeconds: number;
  endSeconds: number;
  totalDuration: number;
  stages: AidpTimelineStage[];
}

/**
 * Place History stages on one real time axis while a task is still running.
 *
 * History reports each stage's real ``start_time``/``end_time`` (epoch
 * seconds), so a running task can show a truthful bar layout. Terminal tasks
 * must not use this: AIDP's Archive has no per-stage start/end times, only
 * durations and percentages, and inferring positions by accumulating
 * durations would fabricate a sequence that may have run in parallel.
 */
export const buildRunningTimeline = (
  stages: AidpTaskDetailStage[],
  nowSeconds: number = Date.now() / 1000
): AidpRunningTimeline | null => {
  const timed = stages.filter(
    (stage) => stage.startSeconds !== null && stage.startSeconds > 0
  );
  if (!timed.length) return null;
  const startSeconds = Math.min(
    ...timed.map((stage) => stage.startSeconds as number)
  );
  const endSeconds = Math.max(
    ...timed.map((stage) => stage.endSeconds ?? nowSeconds),
    startSeconds + 1
  );
  const span = Math.max(1, endSeconds - startSeconds);
  return {
    startSeconds,
    endSeconds,
    totalDuration: Math.max(0, endSeconds - startSeconds),
    stages: stages.map((stage) => {
      if (stage.startSeconds === null) {
        return {
          stage,
          leftPercent: 0,
          widthPercent: 0,
          durationSeconds: 0,
        };
      }
      const stageEnd = stage.endSeconds ?? nowSeconds;
      const durationSeconds = Math.max(0, stageEnd - stage.startSeconds);
      const leftPercent = Math.min(
        100,
        Math.max(0, ((stage.startSeconds - startSeconds) / span) * 100)
      );
      return {
        stage,
        leftPercent,
        widthPercent: Math.min(
          100 - leftPercent,
          Math.max(0, (durationSeconds / span) * 100)
        ),
        durationSeconds,
      };
    }),
  };
};

/** Compact elapsed-time label used by the UCD detail timeline, e.g. 1h 2m 3s. */
export const formatTaskDuration = (
  seconds: number | null | undefined
): string | null => {
  const value = finiteNumber(seconds);
  if (value === null || value < 0) return null;
  const rounded = Math.round(value);
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  const remainder = rounded % 60;
  const parts: string[] = [];
  if (hours) parts.push(`${hours}h`);
  if (minutes) parts.push(`${minutes}m`);
  if (remainder || parts.length === 0) parts.push(`${remainder}s`);
  return parts.join(" ");
};
