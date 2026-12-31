// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { AidpOntologyTask } from "../types/ontology";

/** Task types owned by the ontology library surface, in display order. */
export const ONTOLOGY_TASK_TYPES = [
  "ontology_import",
  "ontology_edit",
  "ontology_delete",
  "ontology_auto_extract",
  "metadata_import",
  "metadata_edit",
  "metadata_delete",
  "metadata_index_create",
  "metadata_unbind",
  "ontology_tag_clear",
] as const;

export type OntologyTaskStatus =
  | "queued"
  | "running"
  | "success"
  | "failed"
  | "partial_success"
  | "terminated";

const TASK_STATUS_MAP: Record<string, OntologyTaskStatus> = {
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

export const ontologyTaskStatus = (
  raw: string | null | undefined
): OntologyTaskStatus =>
  TASK_STATUS_MAP[String(raw ?? "").toLowerCase()] ?? "queued";

export const ONTOLOGY_TASK_STATUS_COLOR: Record<OntologyTaskStatus, string> = {
  queued: "#8c8c8c",
  running: "#0067d1",
  success: "#15a46e",
  failed: "#e02128",
  partial_success: "#d97706",
  terminated: "#e02128",
};

export const ontologyTaskTypeLabel = (
  t: (key: string) => string,
  raw: string | null | undefined
): string => {
  if (!raw) return t("aidpKnowledge.ontologyTaskType.unknown");
  const key = `aidpKnowledge.ontologyTaskType.${raw}`;
  const label = t(key);
  return label === key ? t("aidpKnowledge.ontologyTaskType.unknown") : label;
};

export const ontologyTaskStatusLabel = (
  t: (key: string) => string,
  status: OntologyTaskStatus
): string => t(`aidpKnowledge.ontologyTaskStatus.${status}`);

export interface OntologyTaskErrorInfo {
  code: string | null;
  message: string;
}

/** A partially successful import stores its result summary in error_message. */
export const ontologyTaskErrorInfo = (
  task: AidpOntologyTask,
  language: string
): OntologyTaskErrorInfo | null => {
  const message = task.error_message.trim();
  if (!message) return null;
  if (
    task.task_type === "ontology_import" &&
    task.status === "partial_success"
  ) {
    try {
      const first = JSON.parse(message)?.first_error;
      if (first) {
        const reason = language.startsWith("zh")
          ? first.message_zh || first.message_en
          : first.message_en || first.message_zh;
        if (typeof reason === "string" && reason.trim()) {
          return {
            code: first.error_code == null ? null : String(first.error_code),
            message: reason,
          };
        }
      }
    } catch {
      // Plain-text errors already contain a readable message.
    }
  }
  return { code: null, message };
};
