// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

// Tool configuration related types and interfaces

import { KnowledgeBase } from "@/types/knowledgeBase";

// Re-export ToolKbType for use in other modules
export type ToolKbType =
  | "knowledge_base_search"
  | "dify_search"
  | "datamate_search"
  | "idata_search"
  | "haotian_search"
  | "ragflow_search"
  | "aidp_search"
  | "ind_aidp_search";

// Knowledge base selector component props
export interface KnowledgeBaseSelectorProps {
  isOpen: boolean;
  onClose: () => void;
  onConfirm: (selectedKnowledgeBases: KnowledgeBase[]) => void;
  selectedIds: string[];
  toolType: ToolKbType;
  title?: string;
  maxSelect?: number;
  showCreateButton?: boolean;
  showDeleteButton?: boolean;
  showCheckbox?: boolean;
  // Dify/iData/RAGFlow configuration for fetching knowledge bases
  difyConfig?: {
    serverUrl?: string;
    apiKey?: string;
    userId?: string;
    knowledgeSpaceId?: string;
  };
}

// Get supported knowledge base sources for a tool type
export function getKnowledgeBaseSourcesForTool(toolType: ToolKbType): string[] {
  switch (toolType) {
    case "knowledge_base_search":
      return ["nexent"];
    case "dify_search":
      return ["dify"];
    case "datamate_search":
      return ["datamate"];
    case "idata_search":
      return ["idata"];
    case "ragflow_search":
      return ["ragflow"];
    case "aidp_search":
      return ["aidp"];
    case "ind_aidp_search":
      return ["ind-aidp"];
    default:
      return ["nexent"];
  }
}

// Mapping from skill name to tool type for knowledge base source filtering
const SKILL_TO_TOOL_MAP: Record<string, ToolKbType> = {
  "search-knowledge-base": "knowledge_base_search",
  "search-dify": "dify_search",
  "search-datamate": "datamate_search",
  "search-idata": "idata_search",
  "search-aidp": "aidp_search",
  "search-ragflow": "ragflow_search",
};

/**
 * Get the knowledge base source list for a given skill name.
 * This determines which knowledge bases (by source) are shown in the
 * knowledge base selector modal for each skill type.
 */
export function getKnowledgeBaseSourcesForSkill(skillName: string): string[] {
  const toolType = SKILL_TO_TOOL_MAP[skillName];
  return getKnowledgeBaseSourcesForTool(toolType);
}

/**
 * Get the tool type for a given skill name.
 * Returns the corresponding ToolKbType, or "knowledge_base_search" as default.
 */
export function getToolTypeForSkill(skillName: string, toolName?: string): ToolKbType {
  const linked = Object.values(SKILL_TO_TOOL_MAP).find((name) => name === toolName);
  if (linked) return linked;
  return SKILL_TO_TOOL_MAP[skillName] || "knowledge_base_search";
}

/**
 * Check whether a skill has a knowledge-base-related parameter
 * that requires opening the knowledge base selector.
 * Supports index_names (Nexent/DataMate), dataset_ids (Dify/iData), and kds_list (AIDP).
 */
export function skillRequiresKbSelection(params: { name: string }[]): boolean {
  return params.some(
    (p) =>
      p.name === "index_names" ||
      p.name === "dataset_ids" ||
      p.name === "kds_list"
  );
}

/**
 * Determine the parameter name used to store knowledge base IDs for a given skill.
 * Returns "index_names" for Nexent/DataMate, "kds_list" for AIDP, "dataset_ids" for Dify/iData.
 */
export function getKbParamNameForSkill(skillName: string, toolName?: string): string {
  const toolType = getToolTypeForSkill(skillName, toolName);
  if (toolType === "aidp_search") {
    return "kds_list";
  }
  if (
    toolType === "dify_search" ||
    toolType === "idata_search" ||
    toolType === "haotian_search"
  ) {
    return "dataset_ids";
  }
  return "index_names";
}
