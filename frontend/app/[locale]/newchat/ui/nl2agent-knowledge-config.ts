// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { Tool } from "@/types/agentConfig";
import type { KnowledgeBase } from "@/types/knowledgeBase";
import {
  AIDP_NON_PERSISTED_PARAM_NAMES,
  getSemanticToolName,
  isManagedKnowledgeTool,
  knowledgeScopeParam,
  KNOWLEDGE_SCOPE_FIELDS,
  type ManagedKnowledgeToolName,
} from "@/lib/managedKnowledgeTools";
import type { Nl2aResourceCandidate } from "../adapter/remote-chat-model-adapter";
import type { Nl2AgentResourceParam } from "./nl2agent-resource-config";

export function knowledgeToolName(
  candidate: Nl2aResourceCandidate,
  canonicalTool?: Tool
): ManagedKnowledgeToolName | null {
  if (candidate.resource_type !== "tool") return null;
  const identity = canonicalTool ?? { name: candidate.name };
  return isManagedKnowledgeTool(identity)
    ? (getSemanticToolName(identity) as ManagedKnowledgeToolName)
    : null;
}

export function knowledgeSelectionIds(
  params: Nl2AgentResourceParam[],
  _toolName: ManagedKnowledgeToolName
): string[] {
  let value: unknown = knowledgeScopeParam(params)?.value;
  if (typeof value === "string") {
    const text = value.trim();
    if (!text) return [];
    try {
      value = JSON.parse(text);
    } catch {
      value = text.startsWith("[") ? [] : text.split(",");
    }
  }
  if (!Array.isArray(value)) return [];
  return [
    ...new Set(
      value
        .filter((id) => typeof id === "string" || typeof id === "number")
        .map((id) => String(id).trim())
        .filter(Boolean)
    ),
  ];
}

export function withKnowledgeSelection(
  params: Nl2AgentResourceParam[],
  toolName: ManagedKnowledgeToolName,
  knowledgeBases: KnowledgeBase[]
): Nl2AgentResourceParam[] {
  const aidp = toolName === "aidp_search";
  const name = "index_names";
  const ids = [
    ...new Set(
      knowledgeBases.map((kb) =>
        aidp ? String(kb.id) : String(kb.index_name || kb.id)
      )
    ),
  ];
  const existing = knowledgeScopeParam(params);
  return [
    ...params.filter(
      (param) =>
        !KNOWLEDGE_SCOPE_FIELDS.has(param.name) &&
        (!aidp || !AIDP_NON_PERSISTED_PARAM_NAMES.has(param.name))
    ),
    {
      ...existing,
      name,
      type: "array",
      required: true,
      value: ids,
    },
  ];
}

export function mergeKnowledgeConfig(
  params: Nl2AgentResourceParam[],
  toolName: ManagedKnowledgeToolName,
  values: Record<string, unknown>
): Nl2AgentResourceParam[] {
  const selection = knowledgeScopeParam(params);
  const scope = values.index_names ?? values.kds_list ?? selection?.value;
  return [
    ...params
      .filter(
        (param) =>
          !KNOWLEDGE_SCOPE_FIELDS.has(param.name) &&
          (toolName !== "aidp_search" ||
            !AIDP_NON_PERSISTED_PARAM_NAMES.has(param.name))
      )
      .map((param) =>
        Object.prototype.hasOwnProperty.call(values, param.name)
          ? { ...param, value: values[param.name] }
          : { ...param }
      ),
    {
      ...selection,
      name: "index_names",
      type: "array",
      required: true,
      value: knowledgeSelectionIds(
        [{ name: "index_names", type: "array", required: true, value: scope }],
        toolName
      ),
    },
  ];
}
