// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpDocumentItem,
  AidpUploadTaskStage,
} from "@/ext_components/aidp/shared/types/management";
import {
  AIDP_ALLOWED_EXTENSIONS,
  AIDP_FILE_EXTENSIONS,
} from "@/ext_components/aidp/features/file-import/uploadConstants";
import { splitFileNameExtension, statusCode } from "./aidpKnowledgeDetailUtils";

// History accepts filters 1–5. The rows and filters use the same labels.
export const TASK_STATUS_FILTERS = [
  { value: 1, labelKey: "aidpKnowledge.taskSuccess", kind: "success" },
  { value: 2, labelKey: "aidpKnowledge.taskExtracting", kind: "running" },
  { value: 3, labelKey: "aidpKnowledge.taskFailed", kind: "failed" },
  { value: 4, labelKey: "aidpKnowledge.taskQueued", kind: "running" },
  { value: 5, labelKey: "aidpKnowledge.taskGraphFailed", kind: "failed" },
] as const;

const otherStatusLabels: Record<number, string> = {
  0: "aidpKnowledge.fileStatusNothingToDo",
  6: "aidpKnowledge.fileStatusRemoving",
  7: "aidpKnowledge.fileStatusRemoveFailed",
};

export const taskStatusMeta = (status: AidpDocumentItem["status"]) => {
  const code = statusCode(status) ?? undefined;
  const match = TASK_STATUS_FILTERS.find((item) => item.value === code);
  const kind = match?.kind ?? "unknown";
  const labelKey =
    code === undefined
      ? undefined
      : (match?.labelKey ?? otherStatusLabels[code]);
  return {
    code,
    kind,
    labelKey:
      status === "VECTOR_INGESTION_FAILED"
        ? "aidpKnowledge.taskVectorFailed"
        : labelKey,
    color: code === 4 ? "waiting" : kind,
  } as const;
};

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
    if (name.trim() && parsed !== null)
      result.set(name.trim().toLowerCase(), parsed);
  }
  return result;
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

const OCR_EXTENSIONS = new Set<string>([
  ...AIDP_FILE_EXTENSIONS.DOCUMENT,
  ...AIDP_FILE_EXTENSIONS.IMAGE,
  ...AIDP_FILE_EXTENSIONS.WEB,
]);

export interface AidpTaskDetailStage {
  name: string;
  percent: number | null;
  state: "waiting" | "running" | "success" | "failed";
  duration: number | null;
  current: number | null;
  total: number | null;
}

function stageProgress(
  name: string,
  stage: AidpUploadTaskStage | undefined,
  progress: number | undefined,
  duration: number | undefined,
  taskCode: number | undefined
): AidpTaskDetailStage {
  const status =
    typeof stage?.stage_status === "string"
      ? stage.stage_status.trim().toUpperCase()
      : undefined;
  const current = finiteNumber(stage?.progress_current);
  const total = finiteNumber(stage?.progress_total);
  const hasCounts =
    current !== null &&
    current >= 0 &&
    total !== null &&
    total > 0 &&
    current <= total;
  const raw =
    finiteNumber(stage?.stage_progress_percent) ??
    progress ??
    (hasCounts ? (100 * current) / total : null);
  // AIDP can report 100% before the stage has finished committing its results.
  let state: AidpTaskDetailStage["state"];
  if (taskCode === 4) state = "waiting";
  else if (taskCode === 1) state = "success";
  else if (status === "FAILED" || (taskCode === 5 && name === "graph"))
    state = "failed";
  else if (status === "COMPLETED") state = "success";
  else if (status === "RUNNING") state = "running";
  else if (status === "PENDING") state = "waiting";
  // A graph failure implies ingestion finished even on a sparse retry response.
  else if (taskCode === 5 && name !== "graph" && !stage) state = "success";
  else state = stage || (raw !== null && raw > 0) ? "running" : "waiting";

  return {
    name,
    state,
    percent:
      state === "success"
        ? 100
        : state === "waiting"
          ? 0
          : raw === null
            ? null
            : Math.min(100, Math.max(0, Math.floor(raw))),
    duration: duration !== undefined && duration >= 0 ? duration : null,
    current: hasCounts ? current : null,
    total: hasCounts ? total : null,
  };
}

// History omits future steps. Reserve their share before any metrics arrive.
export function buildTaskProgress(
  task: AidpDocumentItem,
  graphEnabled: boolean
) {
  const meta = taskStatusMeta(task.status);
  const progresses = metrics(task.stage_progresses);
  const durations = metrics(task.stage_durations);
  const reported = new Map<string, AidpUploadTaskStage>();
  for (const stage of Array.isArray(task.stages) ? task.stages : []) {
    if (!isStageObject(stage)) continue;
    const name = String(stage.stage_name ?? "")
      .trim()
      .toLowerCase();
    if (name) reported.set(name, stage);
  }
  const observed = new Set([
    ...reported.keys(),
    ...progresses.keys(),
    ...durations.keys(),
  ]);
  // History can omit the extension from a name that still contains dots.
  const reportedType = task.file_type?.trim().replace(/^\./, "").toLowerCase();
  const type =
    reportedType && AIDP_ALLOWED_EXTENSIONS.some((ext) => ext === reportedType)
      ? reportedType
      : splitFileNameExtension(task.original_file_name || task.file_name)
          .extension.slice(1)
          .toLowerCase();
  const names = new Set<string>();
  if (OCR_EXTENSIONS.has(type) || observed.has("ocr")) names.add("ocr");
  names.add("chunker");
  names.add("embedding");
  names.add("vdb");
  if (graphEnabled || meta.code === 5) names.add("graph");
  for (const name of observed) names.add(name);

  const stages = Array.from(names, (name) =>
    stageProgress(
      name,
      reported.get(name),
      progresses.get(name),
      durations.get(name),
      meta.code
    )
  );
  const sum = stages.reduce((acc, stage) => acc + (stage.percent ?? 0), 0);
  // Only the file's terminal success can complete the overall bar.
  const percent =
    meta.kind === "success"
      ? 100
      : meta.kind === "unknown" && !observed.size
        ? null
        : Math.min(99, Math.round(sum / stages.length));
  return { meta, stages, percent };
}

/** Compact elapsed-time label for a task or stage, e.g. 1h 2m 3s. */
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
