// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export type KnowledgeScopeMode = "inherit" | "override" | "disabled";
export type AidpMetadataFilterOperator =
  | "contains"
  | "is"
  | "starts_with"
  | "ends_with"
  | "not_contains"
  | "is_not"
  | "in"
  | "not_in"
  | "="
  | "!="
  | ">"
  | "<"
  | ">="
  | "<="
  | "before"
  | "after"
  | "empty"
  | "not_empty";

export interface AidpFilterCondition {
  field_name?: string;
  field_type?: "string" | "number" | "date";
  operator: AidpMetadataFilterOperator;
  value?: string | string[] | null;
}

export type AidpMetadataFilterMatch = "all" | "any";

export interface AidpMetadataFilter {
  enabled: boolean;
  match: AidpMetadataFilterMatch;
  conditions: AidpFilterCondition[];
}

export interface ConversationKnowledgeScope {
  schema_version: 1;
  local: {
    mode: KnowledgeScopeMode;
    knowledge_ids: string[];
  };
  aidp: {
    mode: KnowledgeScopeMode;
    kds_ids: string[];
    metadata_filter?: AidpMetadataFilter;
  };
}

export const EMPTY_AIDP_METADATA_FILTER: AidpMetadataFilter = {
  enabled: false,
  match: "all",
  conditions: [],
};

export function normalizeAidpMetadataFilter(
  filter: AidpMetadataFilter | null | undefined
): AidpMetadataFilter {
  if (!filter?.enabled) {
    return EMPTY_AIDP_METADATA_FILTER;
  }
  const seen = new Set<string>();
  const conditions: AidpFilterCondition[] = [];
  filter.conditions.forEach((condition) => {
    const value = Array.isArray(condition.value)
      ? condition.value.map((item) => item.trim())
      : condition.value?.trim();
    const key = JSON.stringify([
      condition.field_name,
      condition.field_type,
      condition.operator,
      value,
    ]);
    if (seen.has(key)) return;
    seen.add(key);
    conditions.push({ ...condition, value });
  });
  return {
    enabled: true,
    match: filter.match,
    conditions,
  };
}

export function withAidpMetadataFilter(
  scope: ConversationKnowledgeScope | null | undefined,
  filter: AidpMetadataFilter | null | undefined
): ConversationKnowledgeScope {
  const base = scope ?? DEFAULT_CONVERSATION_KNOWLEDGE_SCOPE;
  const candidate = normalizeAidpMetadataFilter(filter);
  const enabled = Boolean(
    candidate.enabled &&
    candidate.conditions.length > 0 &&
    base.aidp.mode !== "disabled"
  );
  const normalized: AidpMetadataFilter | undefined = enabled
    ? {
        enabled: true,
        match: candidate.match,
        conditions: candidate.conditions,
      }
    : undefined;
  return {
    ...base,
    schema_version: 1,
    local: { ...base.local },
    aidp: {
      mode: base.aidp.mode,
      kds_ids: [...base.aidp.kds_ids],
      ...(normalized ? { metadata_filter: normalized } : {}),
    },
  };
}

export interface KnowledgeCapabilities {
  agent_id: number;
  version_no: number;
  capability_revision?: string;
  legacy_prompt_warning?: {
    detected: boolean;
    affected_agent_ids: number[];
    reason_code: "STATIC_KNOWLEDGE_SCOPE_REFERENCE";
  };
  sources: {
    local: {
      enabled: boolean;
      max_select: number;
      requires_same_embedding_model: boolean;
      default_summary: string;
      default_knowledge_ids: string[];
      default_range_values: string[];
    };
    aidp: {
      enabled: boolean;
      max_select: number;
      graph_search_enabled?: boolean;
      workbench_graph_search_enabled?: boolean;
      default_summary: string;
      default_knowledge_ids: string[];
      default_range_values: string[];
    };
  };
}

export interface KnowledgeScopeWarning {
  code: string;
  source?: "local" | "aidp";
  count: number;
}

export interface KnowledgeScopeEffectivePreview {
  local: {
    disabled: boolean;
    knowledge_ids: string[];
    display_names: string[];
  };
  aidp: {
    disabled: boolean;
    kds_ids: string[];
    display_names: string[];
    metadata_filter?: AidpMetadataFilter;
  };
}

export interface KnowledgeScopeUpdateResult {
  desired_scope: ConversationKnowledgeScope | null;
  effective_preview: KnowledgeScopeEffectivePreview | null;
  warnings: KnowledgeScopeWarning[];
}

export interface KnowledgeScopeResolution {
  effective: KnowledgeScopeEffectivePreview;
  warnings: KnowledgeScopeWarning[];
}

export const DEFAULT_CONVERSATION_KNOWLEDGE_SCOPE: ConversationKnowledgeScope =
  {
    schema_version: 1,
    local: { mode: "inherit", knowledge_ids: [] },
    aidp: { mode: "inherit", kds_ids: [] },
  };
