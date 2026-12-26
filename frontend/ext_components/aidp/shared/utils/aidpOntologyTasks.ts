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

/** Keep AIDP's own task error code and message for display without rewriting. */
export const ontologyTaskErrorInfo = (
  raw: AidpOntologyTask["error_message"]
): OntologyTaskErrorInfo | null => {
  if (!raw) return null;
  if (typeof raw === "string") {
    const message = raw.trim();
    return message ? { code: null, message } : null;
  }
  const code =
    raw.code !== undefined &&
    raw.code !== null &&
    String(raw.code).trim() !== ""
      ? String(raw.code).trim()
      : null;
  let message = typeof raw.message === "string" ? raw.message.trim() : "";
  if (!message && raw.detail !== undefined && raw.detail !== null) {
    message =
      typeof raw.detail === "string"
        ? raw.detail.trim()
        : JSON.stringify(raw.detail);
  }
  if (!code && !message) return null;
  return { code, message };
};
