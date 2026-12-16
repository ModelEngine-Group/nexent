// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { SkillParam, ToolParam } from "@/types/agentConfig";

export type Nl2AgentResourceParam = ToolParam | SkillParam;

export interface Nl2AgentConfigFieldError {
  field: string;
  message: string;
}

const isMissingValue = (value: unknown): boolean =>
  value === undefined ||
  value === null ||
  value === "" ||
  (Array.isArray(value) && value.length === 0) ||
  (typeof value === "number" && Number.isNaN(value));

export const validateNl2AgentResourceConfig = (
  params: Nl2AgentResourceParam[],
  operations: readonly ("get_email" | "send_email")[] = []
): Nl2AgentConfigFieldError[] => {
  const values = new Map(params.map((param) => [param.name, param.value]));
  const emailOptions = ["email_receive_enabled", "email_send_enabled"].filter((name) => values.has(name));
  const selectionErrors = operations
    .map((operation) => operation === "get_email" ? "email_receive_enabled" : "email_send_enabled")
    .filter((name) => values.get(name) !== true)
    .map((field) => ({ field, message: "Configure the requested email operation" }));
  if (!operations.length && emailOptions.length && !emailOptions.some((name) => values.get(name) === true)) {
    selectionErrors.push({ field: emailOptions[0], message: "Select at least one email operation" });
  }
  return [...selectionErrors, ...params.flatMap((param) => {
    if (param.depends_on && !values.get(param.depends_on)) return [];
    if (!param.required || !isMissingValue(param.value) ||
        ("configured" in param && param.configured && param.value == null)) return [];
    return [
      { field: param.name, message: "Required configuration is missing" },
    ];
  })];
};

export const nl2AgentParamsToRecord = (
  params: Nl2AgentResourceParam[]
): Record<string, unknown> => {
  const values = new Map(params.map((param) => [param.name, param.value]));
  return Object.fromEntries(params
    .filter((param) => !param.name.startsWith("email_") || !param.depends_on || values.get(param.depends_on) === true)
    .filter((param) => !("changed" in param) || param.changed !== false)
    .map((param) => [param.name, param.value]));
};

export const readApiFieldErrors = (
  details: unknown
): Nl2AgentConfigFieldError[] => {
  if (!details || typeof details !== "object") return [];
  const fieldErrors = (details as { field_errors?: unknown }).field_errors;
  if (!Array.isArray(fieldErrors)) return [];
  return fieldErrors.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const field = (item as { field?: unknown }).field;
    const message = (item as { message?: unknown }).message;
    return typeof field === "string" && typeof message === "string"
      ? [{ field, message }]
      : [];
  });
};
