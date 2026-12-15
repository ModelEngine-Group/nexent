// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpDocumentItem,
  AidpUploadTaskStage,
} from "@/ext_components/aidp/shared/types/management";
import { documentStatusMeta } from "./aidpKnowledgeDetailUtils";

export const taskStatusMeta = (status: AidpDocumentItem["status"]) => {
  const meta = documentStatusMeta(status);
  const code = meta?.code;
  const kind =
    code === 1
      ? "success"
      : code === 3 || code === 5
        ? "failed"
        : code === 2 || code === 4
          ? "running"
          : "unknown";
  return {
    code,
    kind,
    labelKey:
      status === "QUEUED"
        ? "aidpKnowledge.taskQueued"
        : status === "VECTOR_INGESTION_FAILED"
          ? "aidpKnowledge.taskVectorFailed"
          : meta?.labelKey,
    color: code === 4 ? "waiting" : kind,
  } as const;
};

export const isTaskRunning = (status: AidpDocumentItem["status"]) =>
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

// History may encode each metric map as a second layer of JSON.
function metrics(value: unknown) {
  if (typeof value === "string") {
    try {
      value = JSON.parse(value);
    } catch {
      return new Map<string, number>();
    }
  }
  const result = new Map<string, number>();
  if (!value || typeof value !== "object" || Array.isArray(value))
    return result;
  for (const [name, raw] of Object.entries(value)) {
    const parsed = finiteNumber(raw);
    if (name.trim() && parsed !== null) result.set(name.trim(), parsed);
  }
  return result;
}

export function positiveEpoch(value: unknown) {
  const n = finiteNumber(value);
  return n !== null && n > 0 ? n : null;
}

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

export interface AidpTaskDetailStage {
  name: string;
  /** Clamped percentage reported by History. */
  percent: number | null;
  status: string | null;
  /** Stage duration in seconds. */
  duration: number | null;
  /** Real History stage start (epoch seconds), null when AIDP reports 0. */
  startSeconds: number | null;
  /** Real History stage end (epoch seconds), null while running or unknown. */
  endSeconds: number | null;
}

export function buildTaskDetailStages(
  task: AidpDocumentItem
): AidpTaskDetailStage[] {
  const progresses = metrics(task.stage_progresses);
  const durations = metrics(task.stage_durations);
  const stages = new Map<string, AidpUploadTaskStage>();
  for (const stage of Array.isArray(task.stages) ? task.stages : []) {
    if (!isStageObject(stage)) continue;
    const name = String(stage.stage_name ?? "").trim();
    if (name) stages.set(name, stage);
  }
  // Keep History order, including stages reported only in the summary maps.
  for (const name of [...progresses.keys(), ...durations.keys()]) {
    if (!stages.has(name)) stages.set(name, { stage_name: name });
  }
  return Array.from(stages, ([name, stage]) => {
    const status =
      typeof stage.stage_status === "string"
        ? stage.stage_status.trim().toUpperCase()
        : null;
    const value =
      finiteNumber(stage.stage_progress_percent) ??
      progresses.get(name) ??
      (status === "COMPLETED" ? 100 : status === "PENDING" ? 0 : undefined);
    const start =
      positiveEpoch(stage.start_time) ?? positiveEpoch(stage.first_start_time);
    const end = positiveEpoch(stage.end_time);
    const duration = durations.get(name);
    return {
      name,
      percent: value === undefined ? null : Math.min(100, Math.max(0, value)),
      status,
      duration:
        duration !== undefined && duration >= 0
          ? duration
          : start && end && end >= start
            ? end - start
            : null,
      startSeconds: start,
      endSeconds: end,
    };
  });
}

// Stage counters have different units. Only average reported percentages.
export function estimateTaskProgress(
  task: AidpDocumentItem,
  stages: AidpTaskDetailStage[]
) {
  const meta = taskStatusMeta(task.status);
  if (meta.kind === "success") return 100;
  if (meta.code === 4 && !stages.length) return 0;
  if (!stages.length) return null;
  let total = 0;
  for (const stage of stages) {
    if (stage.percent === null) return null;
    total += stage.percent;
  }
  return Math.round(total / stages.length);
}

/** Compact elapsed-time label used by the UCD detail timeline, e.g. 1h 2m 3s. */
export const formatTaskDuration = (
  seconds: number | string | null | undefined
): string | null => {
  const value = finiteNumber(seconds);
  if (value === null || value < 0) return null;
  if (value > 0 && value < 1) return Math.round(value * 1000) + "ms";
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
