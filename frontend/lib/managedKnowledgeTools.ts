// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { Tool, ToolParam } from "@/types/agentConfig";
import { parseKbIds } from "@/lib/utils";

export const KNOWLEDGE_SEARCH_TOOL_NAMES = new Set([
  "knowledge_base_search",
  "datamate_search",
  "dify_search",
  "idata_search",
  "haotian_search",
  "ragflow_search",
  "aidp_search",
  "ind_aidp_search",
]);

export const KNOWLEDGE_SCOPE_FIELDS = new Set([
  "index_names",
  "dataset_ids",
  "kds_list",
]);

export function knowledgeScopeParam<T extends { name: string }>(params: T[]) {
  return (
    params.find(({ name }) => name === "index_names") ??
    params.find(({ name }) => KNOWLEDGE_SCOPE_FIELDS.has(name))
  );
}

export function canonicalKnowledgeToolParams(
  params: ToolParam[],
  toolName?: string
): ToolParam[] {
  if (!toolName || !KNOWLEDGE_SEARCH_TOOL_NAMES.has(toolName)) return params;
  const editableParams =
    toolName === "ind_aidp_search"
      ? params.filter(({ name }) => name !== "kwargs")
      : params;
  const field = knowledgeScopeParam(editableParams);
  if (!field) return editableParams;
  return editableParams.flatMap((param) => {
    if (param === field) {
      const value = param.value;
      return [
        {
          ...param,
          name: "index_names",
          type: "array",
          value:
            typeof value === "string"
              ? parseKbIds(value)
                  .map((id) => id.trim())
                  .filter(Boolean)
              : (value ?? undefined),
        },
      ];
    }
    return KNOWLEDGE_SCOPE_FIELDS.has(param.name) ? [] : [param];
  });
}

export const MANAGED_KNOWLEDGE_TOOL_NAMES = [
  "knowledge_base_search",
  "aidp_search",
] as const;

export type ManagedKnowledgeToolName =
  (typeof MANAGED_KNOWLEDGE_TOOL_NAMES)[number];

export const AIDP_NON_PERSISTED_PARAM_NAMES = new Set([
  "display_names",
  "server_url",
  "api_key",
  "tenant_id",
  "kds_name_to_id_map",
  "observer",
]);

export const getSemanticToolName = (tool: Pick<Tool, "name" | "origin_name">) =>
  tool.origin_name || tool.name;

export const isManagedKnowledgeTool = (
  tool: Pick<Tool, "name" | "origin_name">
): boolean =>
  MANAGED_KNOWLEDGE_TOOL_NAMES.includes(
    getSemanticToolName(tool) as ManagedKnowledgeToolName
  );

export const isAidpManagedKnowledgeTool = (
  tool: Pick<Tool, "name" | "origin_name">
): boolean => getSemanticToolName(tool) === "aidp_search";
