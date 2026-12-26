// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  API_ENDPOINTS,
  ApiError,
  fetchWithErrorHandling,
  toApiError,
} from "./api";

import { NAME_CHECK_STATUS } from "@/const/agentConfig";
import { normalizeAidpCapParams } from "@/lib/aidpRetrievalConfig";
import { canonicalKnowledgeToolParams } from "@/lib/managedKnowledgeTools";
import { fetchWithAuth, getAuthHeaders } from "@/lib/auth";
import { convertParamType } from "@/lib/utils";
import log from "@/lib/logger";
import { extractFilenameFromContentDisposition } from "@/lib/downloadFilename";
import type {
  Agent,
  AgentDiscoveryPage,
  AgentDiscoveryRequest,
  CollaboratorCandidate,
  PublishedAgent,
  Skill,
  ToolDisplayTextPack,
  ToolDisplayTextUpdateRequest,
} from "@/types/agentConfig";
import yaml from "js-yaml";
import type { GrantPayload } from "@/types/resourceGrant";
import type { SkillFileNode } from "@/types/skill";
import type { TagResourcePredicate } from "@/types/tagManagement";

/**
 * Normalize tags field into a string array.
 * Ant Design mode="tags" sends a string when only one tag is entered, and
 * malformed/persisted data may also carry a non-array tags value, including a
 * stringified array such as "['tag1', 'tag2']" or '["a", "b"]'. A plain
 * non-empty scalar is treated as a single tag; anything else becomes an array.
 */
export function normalizeTags(tags: unknown): string[] {
  if (Array.isArray(tags)) return cleanTagList(tags);
  if (typeof tags === "string") {
    const trimmed = tags.trim();
    if (trimmed === "") return [];
    const parsed = parseStringifiedTagArray(trimmed);
    if (parsed !== null) return parsed;
    return [trimmed];
  }
  return [];
}

function cleanTagList(values: unknown[]): string[] {
  return values
    .filter((value): value is string => typeof value === "string")
    .map((value) => value.trim())
    .filter((value) => value !== "");
}

/**
 * Recover individual tags from a stringified array, or return null when the
 * value does not look like an array. Array-like input that cannot be parsed
 * yields an empty array so an unrecoverable value is ignored, not rendered.
 */
function parseStringifiedTagArray(value: string): string[] | null {
  if (!value.startsWith("[") || !value.endsWith("]")) return null;
  const candidates = [
    value,
    value
      .replace(/"/g, "`")
      .replace(/'/g, '"')
      .replace(/\bTrue\b/g, "true")
      .replace(/\bFalse\b/g, "false")
      .replace(/\bNone\b/g, "null"),
  ];
  for (const candidate of candidates) {
    try {
      const parsed = JSON.parse(candidate);
      if (Array.isArray(parsed)) return cleanTagList(parsed);
    } catch {
      // Try the next candidate representation.
    }
  }
  return [];
}

/**
 * Parse tool inputs string to extract parameter information
 * @param inputsString The inputs string from tool data
 * @returns Parsed inputs object with parameter names and descriptions
 */
export const parseToolInputs = (inputsString: string): Record<string, any> => {
  if (!inputsString) {
    return {};
  }

  // Some frontend paths may already provide parsed object.
  if (typeof inputsString === "object") {
    return inputsString as Record<string, any>;
  }

  if (typeof inputsString !== "string") {
    return {};
  }

  try {
    return JSON.parse(inputsString);
  } catch (error) {
    try {
      const normalizedString = inputsString
        .replace(/"/g, "`")
        .replace(/'/g, '"')
        .replace(/\bTrue\b/g, "true")
        .replace(/\bFalse\b/g, "false")
        .replace(/\bNone\b/g, "null");
      return JSON.parse(normalizedString);
    } catch (error) {
      log.warn("Failed to parse tool inputs:", inputsString, error);
      return {};
    }
  }
};

/**
 * Extract parameter names from parsed inputs
 * @param parsedInputs Parsed inputs object
 * @returns Array of parameter names
 */
export const extractParameterNames = (
  parsedInputs: Record<string, any>
): string[] => {
  return Object.keys(parsedInputs);
};

/**
 * get tool list from backend
 * @returns converted tool list
 */
export const fetchTools = async () => {
  try {
    const response = await fetch(
      `${API_ENDPOINTS.tool.list}?schema_version=2`,
      {
        headers: getAuthHeaders(),
      }
    );
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }
    const data = await response.json();

    // convert backend Tool format to frontend Tool format
    const formattedTools = data.map((tool: any) => ({
      id: String(tool.tool_id),
      name: tool.name,
      config_source: tool.config_source as "tool" | undefined,
      origin_name: tool.origin_name,
      description: tool.description,
      description_zh: tool.description_zh,
      source: tool.source,
      is_available: tool.is_available,
      is_user_selectable: tool.is_user_selectable !== false,
      blocked_by_denylist: tool.blocked_by_denylist === true,
      mcp_grant_missing: tool.mcp_grant_missing === true,
      create_time: tool.create_time,
      usage: tool.usage, // New: handle usage field
      category: tool.category,
      protocol_title: tool.protocol_title,
      display_text: tool.display_text,
      display_text_editable: tool.display_text_editable === true,
      labels: Array.isArray(tool.labels)
        ? tool.labels
        : typeof tool.labels === "string"
          ? (() => {
              try {
                const p = JSON.parse(tool.labels);
                return Array.isArray(p) ? p : [];
              } catch {
                return [];
              }
            })()
          : [],
      updated_by: tool.updated_by || "",
      updated_by_name: tool.updated_by_name || "",
      updated_by_cas_username: tool.updated_by_cas_username,
      inputs: tool.inputs,
      initParams: canonicalKnowledgeToolParams(
        tool.params.map((param: any) => {
          return {
            name: param.name,
            type: convertParamType(param.type),
            required: !param.optional,
            value: param.default,
            description: param.description,
            description_zh: param.description_zh,
            // Bind Pydantic Field constraints (ge/le/gt/lt/...) so the
            // config modal can validate non-required numeric params.
            constraints:
              param.constraints &&
              typeof param.constraints === "object" &&
              Object.keys(param.constraints).length > 0
                ? param.constraints
                : undefined,
          };
        }),
        tool.source === "local" ? tool.origin_name || tool.name : undefined
      ),
    }));

    return {
      success: true,
      data: formattedTools,
      message: "",
    };
  } catch (error) {
    log.error("Error fetching tool list:", error);
    return {
      success: false,
      data: [],
      message: "agentConfig.tools.fetchFailed",
    };
  }
};

/**
 * get agent list from backend (basic info only)
 * @param tenantId optional tenant ID for filtering
 * @returns list of agents with basic info (id, name, description, is_available)
 */
type AgentListApiItem = {
  agent_id: number | string;
  name: string;
  display_name?: string;
  description: string;
  author?: string;
  author_cas_username?: string | null;
  created_by?: string | null;
  create_time?: string;
  update_time?: string;
  tags?: unknown;
  model_ids?: number[];
  model_id?: number;
  model_names?: string[];
  model_name?: string;
  is_available?: boolean;
  unavailable_reasons?: string[];
  group_ids?: number[];
  is_new?: boolean;
  permission?: "EDIT" | "READ_ONLY";
  is_published?: boolean;
  current_version_no?: number;
  version_label?: string | null;
  version_create_time?: string | null;
  is_main_agent?: boolean;
  is_a2a_server?: boolean;
  allow_chat_metadata?: boolean;
  enable_protocol_repair_retry?: boolean;
  enable_memory?: boolean;
  model_params_override?: Agent["model_params_override"];
  icon_url?: string;
  repository_info?: Agent["repository_info"];
  latest_review?: Agent["latest_review"];
};

const formatAgentListItem = (agent: AgentListApiItem): Agent =>
  ({
    id: String(agent.agent_id),
    name: agent.name,
    display_name: agent.display_name || agent.name,
    description: agent.description,
    author: agent.author,
    author_cas_username: agent.author_cas_username,
    created_by: agent.created_by,
    create_time: agent.create_time,
    update_time: agent.update_time,
    tags: normalizeTags(agent.tags),
    model_ids: agent.model_ids || (agent.model_id ? [agent.model_id] : []),
    model_names:
      agent.model_names || (agent.model_name ? [agent.model_name] : []),
    is_available: agent.is_available,
    unavailable_reasons: agent.unavailable_reasons || [],
    group_ids: agent.group_ids || [],
    is_new: agent.is_new || false,
    permission: agent.permission,
    is_published: agent.is_published,
    current_version_no: agent.current_version_no,
    version_label: agent.version_label,
    version_create_time: agent.version_create_time,
    is_main_agent: agent.is_main_agent,
    is_a2a_server: agent.is_a2a_server || false,
    allow_chat_metadata: agent.allow_chat_metadata ?? false,
    enable_protocol_repair_retry: agent.enable_protocol_repair_retry ?? false,
    enable_memory: agent.enable_memory ?? true,
    model_params_override: agent.model_params_override ?? null,
    icon_url: agent.icon_url,
    repository_info: agent.repository_info,
    latest_review: agent.latest_review,
  }) as unknown as Agent;

export type AgentListFilters = {
  tenantId?: string | null;
  enabled?: boolean;
  includeRepositoryInfo?: boolean;
  permission?: "EDIT" | "READ_ONLY";
  tagPredicates?: TagResourcePredicate[];
  searchTagPredicates?: TagResourcePredicate[];
  createdBy?: string;
  createdByNot?: string;
  search?: string;
  page?: number;
  pageSize?: number;
  /** When true, request the latest-published-first ordering. */
  sortByUpdateTime?: boolean;
};

export type AgentListPagination = {
  page: number;
  pageSize: number;
  total: number;
  totalPages: number;
};

export type PagedAgentList = {
  agents: Agent[];
  pagination: AgentListPagination;
  creatorCounts?: { all: number; created: number; others: number };
};

export const fetchAgentList = async (
  tenantId?: string,
  includeVersionLabel = false
) => {
  try {
    const trimmedTenantId = tenantId?.trim();
    let url = trimmedTenantId
      ? `${API_ENDPOINTS.agent.list}?tenant_id=${encodeURIComponent(trimmedTenantId)}`
      : API_ENDPOINTS.agent.list;
    if (includeVersionLabel) {
      url += `${trimmedTenantId ? "&" : "?"}include_version_label=true`;
    }
    const response = await fetch(url, {
      headers: getAuthHeaders(),
    });
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }
    const data = await response.json();

    // convert backend data to frontend format (basic info only)
    const formattedAgents = data.map(formatAgentListItem);

    return {
      success: true,
      data: formattedAgents,
      message: "",
    };
  } catch (error) {
    log.error("Failed to fetch agent list:", error);
    return {
      success: false,
      data: [],
      message: "agentConfig.agents.listFetchFailed",
    };
  }
};

export const fetchPagedAgentList = async (
  filters: AgentListFilters
): Promise<{ success: boolean; data: PagedAgentList; message: string }> => {
  try {
    const queryParams = new URLSearchParams();
    const tenantId = filters.tenantId?.trim();
    if (tenantId) queryParams.set("tenant_id", tenantId);
    if (filters.permission) queryParams.set("permission", filters.permission);
    if (filters.createdBy) queryParams.set("created_by", filters.createdBy);
    if (filters.createdByNot)
      queryParams.set("created_by_not", filters.createdByNot);
    if (filters.tagPredicates?.length)
      queryParams.set("tag_predicates", JSON.stringify(filters.tagPredicates));
    if (filters.searchTagPredicates?.length)
      queryParams.set(
        "search_tag_predicates",
        JSON.stringify(filters.searchTagPredicates)
      );
    if (filters.search?.trim())
      queryParams.set("search", filters.search.trim());
    if (filters.includeRepositoryInfo)
      queryParams.set("include_repository_info", "true");
    if (filters.sortByUpdateTime)
      queryParams.set("sort_by_update_time", "true");
    queryParams.set("page", String(filters.page ?? 1));
    queryParams.set("page_size", String(filters.pageSize ?? 20));

    const response = await fetch(
      `${API_ENDPOINTS.agent.listPage}?${queryParams.toString()}`,
      { headers: getAuthHeaders() }
    );
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }
    const data = await response.json();
    return {
      success: true,
      data: {
        agents: (data.items || []).map(formatAgentListItem),
        creatorCounts: data.creator_counts,
        pagination: {
          page: data.pagination.page,
          pageSize: data.pagination.page_size,
          total: data.pagination.total,
          totalPages: data.pagination.total_pages,
        },
      },
      message: "",
    };
  } catch (error) {
    log.error("Failed to fetch paged agent list:", error);
    return {
      success: false,
      data: {
        agents: [],
        pagination: {
          page: filters.page ?? 1,
          pageSize: filters.pageSize ?? 20,
          total: 0,
          totalPages: 0,
        },
      },
      message: "agentConfig.agents.listFetchFailed",
    };
  }
};

/**
 * Fetch published agent list - gets agents with their current published version info
 * First queries all agents with version_no=0, then retrieves the published version snapshot
 * for each agent that has current_version_no > 0
 * @returns list of published agents with version information
 */
export const fetchPublishedAgentList = async () => {
  try {
    const response = await fetch(API_ENDPOINTS.agent.publishedList, {
      headers: getAuthHeaders(),
    });
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }
    const data = await response.json();

    // Convert backend data to frontend format
    const formattedAgents = data.map((agent: any) => ({
      id: String(agent.agent_id),
      agent_id: Number(agent.agent_id),
      name: agent.name,
      display_name: agent.display_name || agent.name,
      description: agent.description,
      author: agent.author,
      author_cas_username: agent.author_cas_username,
      model_ids: agent.model_ids || (agent.model_id ? [agent.model_id] : []),
      model_names:
        agent.model_names || (agent.model_name ? [agent.model_name] : []),
      is_available: agent.is_available,
      is_main_agent: agent.is_main_agent,
      unavailable_reasons: agent.unavailable_reasons || [],
      group_ids: agent.group_ids || [],
      is_new: agent.is_new || false,
      permission: agent.permission,
      current_version_no: agent.current_version_no,
      knowledge_sources: agent.knowledge_sources,
      version_name: agent.version_name,
      greeting_message: agent.greeting_message,
      example_questions: agent.example_questions || [],
      allow_chat_metadata: agent.allow_chat_metadata ?? false,
      model_params_override: agent.model_params_override ?? null,
      enable_protocol_repair_retry: agent.enable_protocol_repair_retry ?? false,
      enable_memory: agent.enable_memory ?? true,
      icon_url: agent.icon_url,
      tags: Array.isArray(agent.tags)
        ? agent.tags.filter(
            (tag: unknown): tag is string => typeof tag === "string"
          )
        : [],
    }));

    return {
      success: true,
      data: formattedAgents,
      message: "",
    };
  } catch (error) {
    log.error("Failed to fetch published agent list:", error);
    return {
      success: false,
      data: [],
      message: "agentConfig.agents.publishedListFetchFailed",
    };
  }
};

export async function fetchCollaboratorCandidates(
  signal: AbortSignal
): Promise<CollaboratorCandidate[]> {
  const response = await fetchWithErrorHandling(
    API_ENDPOINTS.agent.collaboratorCandidates,
    { headers: getAuthHeaders(), signal }
  );
  const candidates: (Omit<CollaboratorCandidate, "id" | "version_name"> & {
    agent_id: number;
    version_name: string | null;
  })[] = await response.json();
  return candidates.map(({ agent_id, ...candidate }) => ({
    ...candidate,
    id: String(agent_id),
    version_name: candidate.version_name ?? undefined,
  }));
}

export async function fetchAgentDiscoveryPage(
  { tab, page, pageSize, search, agentIds }: AgentDiscoveryRequest,
  signal?: AbortSignal
): Promise<AgentDiscoveryPage> {
  const params = new URLSearchParams({
    tab,
    page: String(page),
    page_size: String(pageSize),
  });
  if (search?.trim()) params.set("search", search.trim());
  for (const agentId of agentIds ?? [])
    params.append("agent_id", String(agentId));
  const response = await fetchWithErrorHandling(
    `${API_ENDPOINTS.agent.publishedDiscovery}?${params}`,
    { headers: getAuthHeaders(), signal }
  );
  const result: { items: Omit<PublishedAgent, "id">[]; total: number } =
    await response.json();
  return {
    total: result.total,
    items: result.items.map((item) => ({ ...item, id: String(item.agent_id) })),
  };
}

export async function fetchPublishedAgentForChat(
  agentId: number,
  signal?: AbortSignal
): Promise<Agent | null> {
  try {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.agent.publishedDetail(agentId),
      {
        headers: getAuthHeaders(),
        signal,
      }
    );
    const {
      group_ids,
      ...agent
    }: Omit<PublishedAgent, "group_ids"> & {
      group_ids?: number[];
    } = await response.json();
    return {
      ...agent,
      id: String(agent.agent_id),
      model: agent.model_name ?? "",
      max_step: 8,
      provide_run_summary: false,
      tools: [],
      ...(Array.isArray(group_ids) ? { group_ids } : {}),
    };
  } catch (error) {
    if (error instanceof ApiError && error.code === 404) return null;
    throw error;
  }
}

/**
 * update tool config
 * @param toolId tool id
 * @param agentId agent id
 * @param params tool params config
 * @param enable whether enable tool
 * @returns update result
 */
export const updateToolConfig = async (
  toolId: number,
  agentId: number,
  params: Record<string, any>,
  enable: boolean
): Promise<{
  success: boolean;
  data: unknown;
  message: string;
  error?: ApiError;
}> => {
  try {
    // Legacy AIDP instances stored hybrid_top_k/graph_top_k as 0; resolve
    // them to the positive default before the strict backend range check.
    const normalizedParams = normalizeAidpCapParams(params);
    const response = await fetchWithErrorHandling(API_ENDPOINTS.tool.update, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        tool_id: toolId,
        agent_id: agentId,
        params: normalizedParams,
        enabled: enable,
      }),
    });

    if (!response.ok) {
      let reason = `Request failed: ${response.status}`;
      try {
        const errorBody = await response.json();
        reason =
          errorBody?.message ||
          errorBody?.detail?.message ||
          errorBody?.detail ||
          reason;
      } catch {
        // Keep the HTTP status fallback when the response is not JSON.
      }
      throw new Error(String(reason));
    }

    const data = await response.json();
    return {
      success: true,
      data: data,
      message: "Tool configuration updated successfully",
    };
  } catch (error) {
    log.error("Failed to update tool configuration:", error);
    const apiError = toApiError(
      error,
      "Failed to update tool configuration, please try again later"
    );
    return {
      success: false,
      data: null,
      message: apiError.message,
      error: apiError,
    };
  }
};

/**
 * Edit one locale of an MCP tool's display text. Returns the updated pack.
 */
export const updateToolDisplayText = async (
  payload: ToolDisplayTextUpdateRequest
): Promise<{
  success: boolean;
  data: ToolDisplayTextPack | null;
  message: string;
  error?: ApiError;
}> => {
  try {
    const response = await fetchWithErrorHandling(API_ENDPOINTS.tool.displayText, {
      method: "PUT",
      headers: getAuthHeaders(),
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      let reason = `Request failed: ${response.status}`;
      try {
        const errorBody = await response.json();
        reason =
          errorBody?.message ||
          errorBody?.detail?.message ||
          errorBody?.detail ||
          reason;
      } catch {
        // Keep the HTTP status fallback when the response is not JSON.
      }
      throw new Error(String(reason));
    }
    const data = await response.json();
    return { success: true, data: data.display_text ?? null, message: "" };
  } catch (error) {
    log.error("Failed to update tool display text:", error);
    const apiError = toApiError(
      error,
      "Failed to update tool display text, please try again later"
    );
    return { success: false, data: null, message: apiError.message, error: apiError };
  }
};

/**
 * Fetch display text packs for system-managed tools (excluded from /tool/list).
 * Returns a map keyed by tool name; callers cache it alongside the tool list.
 */
export const fetchManagedDisplayText = async (): Promise<
  Record<string, ToolDisplayTextPack>
> => {
  try {
    const response = await fetch(API_ENDPOINTS.tool.managedDisplayText, {
      headers: getAuthHeaders(),
    });
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }
    const data = await response.json();
    return (data.display_text ?? {}) as Record<string, ToolDisplayTextPack>;
  } catch (error) {
    log.error("Error fetching managed display text:", error);
    return {};
  }
};

/**
 * search tool config
 * @param toolId tool id
 * @param agentId agent id
 * @returns tool config info
 */
export const searchToolConfig = async (toolId: number, agentId: number) => {
  try {
    const response = await fetch(
      `${API_ENDPOINTS.tool.search}?schema_version=2`,
      {
        method: "POST",
        headers: getAuthHeaders(),
        body: JSON.stringify({
          tool_id: toolId,
          agent_id: agentId,
        }),
      }
    );

    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }

    const data = await response.json();
    return {
      success: true,
      data: {
        params: data.params,
        enabled: data.enabled,
        config_source: data.config_source as "tool" | undefined,
        configured_fields: data.configured_fields as string[] | undefined,
      },
      message: "",
    };
  } catch (error) {
    log.error("Failed to search tool configuration:", error);
    return {
      success: false,
      data: null,
      message: "Failed to search tool configuration, please try again later",
    };
  }
};

/**
 * load last tool config
 * @param toolId tool id
 * @returns last tool config info
 */
export const loadLastToolConfig = async (toolId: number) => {
  try {
    const response = await fetch(
      `${API_ENDPOINTS.tool.loadConfig(toolId)}?schema_version=2`,
      {
        method: "GET",
        headers: getAuthHeaders(),
      }
    );

    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }

    const data = await response.json();
    return {
      success: true,
      data: data.message, // Backend returns config in message field
      message: "",
    };
  } catch (error) {
    log.error("Failed to load last tool configuration:", error);
    return {
      success: false,
      data: null,
      message: "Failed to load last tool configuration, please try again later",
    };
  }
};

/**
 * Update Agent information
 * @param agentId agent id
 * @param name agent name
 * @param description agent description
 * @param modelName model name
 * @param maxSteps maximum steps
 * @param provideRunSummary whether to provide run summary
 * @returns update result
 */
export interface UpdateAgentInfoPayload {
  agent_id?: number;
  name?: string;
  display_name?: string;
  description?: string;
  author?: string;
  author_cas_username?: string | null;
  prompt?: string;
  /** Replaces the group grants; an empty item list removes every group grant. */
  grant?: GrantPayload;
  model_ids?: number[];
  max_steps?: number;
  requested_output_tokens?: number | null;
  // v2.6.0: per-agent overrides for model inference params.
  // Shape: { "<model_id>": { temperature?: number|null, top_p?: number|null, extra_params?: Record<string, unknown>|null } }
  model_params_override?: Record<
    string,
    {
      parameter_values?: Record<string, unknown>;
      context_window_tokens?: number;
      custom_overrides?: Record<string, unknown>;
      temperature?: number | null;
      top_p?: number | null;
      extra_params?: Record<string, unknown> | null;
    }
  > | null;
  is_main_agent?: boolean;
  provide_run_summary?: boolean;
  allow_chat_metadata?: boolean;
  enable_protocol_repair_retry?: boolean;
  enable_memory?: boolean;
  enable_context_manager?: boolean;
  is_a2a?: boolean;
  verification_config?: Record<string, any>;
  enabled?: boolean;
  business_description?: string;
  business_logic_model_name?: string;
  business_logic_model_id?: number;
  enabled_tool_ids?: number[];
  shared_tool_params?: Record<number, Record<string, unknown>>;
  tool_params?: Record<number, Record<string, unknown>>;
  enabled_skill_ids?: number[];
  skill_instances?: Array<{
    skill_id: number;
    enabled?: boolean;
    config_values?: Record<string, unknown>;
  }>;
  related_agent_ids?: number[];
  related_agents?: { agent_id: number; version_no: number | null }[];
  expected_related_agents?: { agent_id: number; version_no: number | null }[];
  related_external_agent_ids?: number[];
  greeting_message?: string;
  example_questions?: string[];
  icon_url?: string;
}

export const updateAgentInfo = async (payload: UpdateAgentInfoPayload) => {
  try {
    const response = await fetchWithErrorHandling(API_ENDPOINTS.agent.update, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify(payload),
    });

    const data = await response.json();
    return {
      success: true,
      data: data,
      message: "Agent updated successfully",
      error: undefined,
    };
  } catch (error) {
    log.error("Failed to update Agent:", error);
    const apiError = toApiError(
      error,
      "Failed to update Agent, please try again later"
    );
    return {
      success: false,
      data: null,
      message: apiError.message,
      error: apiError,
    };
  }
};

/**
 * Delete Agent
 * @param agentId agent id
 * @param tenantId optional tenant ID for filtering (uses auth if not provided)
 * @returns delete result
 */
export const deleteAgent = async (agentId: number, tenantId?: string) => {
  try {
    const url = tenantId
      ? `${API_ENDPOINTS.agent.delete}?tenant_id=${encodeURIComponent(tenantId)}`
      : API_ENDPOINTS.agent.delete;
    await fetchWithErrorHandling(url, {
      method: "DELETE",
      headers: getAuthHeaders(),
      body: JSON.stringify({ agent_id: agentId }),
    });

    return {
      success: true,
      message: "Agent deleted successfully",
    };
  } catch (error) {
    log.error("Failed to delete Agent:", error);
    const apiError = toApiError(error, "Failed to delete Agent");
    return {
      success: false,
      message: apiError.message,
      error: apiError,
    };
  }
};

/**
 * export agent configuration
 * @param agentId agent id to export
 * @returns export result with data (JSON string or null if ZIP download triggered)
 */
export const exportAgent = async (agentId: number) => {
  try {
    const response = await fetch(API_ENDPOINTS.agent.export, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ agent_id: agentId }),
    });

    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }

    const contentType = response.headers.get("Content-Type") || "";

    if (contentType.includes("application/zip")) {
      const blob = await response.blob();
      const contentDisposition = response.headers.get("Content-Disposition");
      const filename =
        extractFilenameFromContentDisposition(contentDisposition) ||
        `agent_${agentId}.zip`;
      downloadBlob(blob, filename);
      return {
        success: true,
        data: null,
        message: "Agent exported with skills as ZIP",
      };
    }

    const data = await response.json();

    if (data.code === 0) {
      return {
        success: true,
        data: data.data,
        message: data.message,
      };
    } else {
      return {
        success: false,
        data: null,
        message: data.message || "Export failed",
      };
    }
  } catch (error) {
    log.error("Failed to export Agent:", error);
    return {
      success: false,
      data: null,
      message: "Export failed, please try again later",
    };
  }
};

/**
 * Extract filename from Content-Disposition header
 * Handles RFC 5987 filename* (UTF-8 percent-encoded), quoted and unquoted filename values
 * @param contentDisposition The Content-Disposition header value
 * @returns Extracted filename or null if not found
 */
export { extractFilenameFromContentDisposition };

/**
 * Trigger browser download of a Blob
 */
const downloadBlob = (blob: Blob, filename: string) => {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
};

/**
 * import agent configuration
 * @param agentId main agent id
 * @param agentInfo agent configuration data
 * @param options import options including optional skill ZIPs
 * @returns import result
 */
export interface SkillResolution {
  skill_name: string;
  action: "rename" | "use_existing";
  new_name?: string;
}

export interface SkillConflict {
  skill_name: string;
  suggested_new_name: string;
}

export const checkAgentSkillConflicts = async (skillNames: string[]) => {
  try {
    const response = await fetch(API_ENDPOINTS.agent.checkSkills, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ skill_names: skillNames }),
    });
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }
    const data = await response.json();
    return {
      success: true,
      data: Array.isArray(data.skill_conflicts)
        ? (data.skill_conflicts as SkillConflict[])
        : [],
      message: "",
    };
  } catch (error) {
    log.error("Failed to check Agent skill conflicts:", error);
    return {
      success: false,
      data: [] as SkillConflict[],
      message: "Failed to check Agent skill conflicts",
    };
  }
};

export const importAgent = async (
  agentInfo: any,
  options?: {
    forceImport?: boolean;
    skillZips?: Array<{ skill_name: string; skill_zip_base64: string }>;
    skillResolutions?: SkillResolution[];
  }
) => {
  try {
    const payload: any = {
      agent_info: agentInfo,
      force_import: options?.forceImport ?? false,
    };
    if (options?.skillZips && options.skillZips.length > 0) {
      payload.skills = options.skillZips;
    }
    if (options?.skillResolutions && options.skillResolutions.length > 0) {
      payload.skill_resolutions = options.skillResolutions;
    }
    const response = await fetch(API_ENDPOINTS.agent.import, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify(payload),
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      const errMsg = errorData?.message ?? errorData?.detail;
      if (typeof errMsg === "object" && errMsg !== null) {
        const apiError = new ApiError(
          errorData?.code ?? response.status,
          typeof errorData?.message === "string"
            ? errorData.message
            : errMsg?.type === "skill_duplicate"
              ? "Skill name conflict detected"
              : "Failed to import Agent, please try again later",
          errorData?.details
        );
        return {
          success: false,
          data: { detail: errMsg },
          message: apiError.message,
          error: apiError,
        };
      }
      const error = new ApiError(
        errorData?.code ?? response.status,
        typeof errMsg === "string"
          ? errMsg
          : `Request failed: ${response.status}`,
        errorData?.details
      );
      (error as any).detail = errMsg;
      throw error;
    }

    const data = await response.json();
    return {
      success: true,
      data: data,
      message: "Agent imported successfully",
      error: undefined,
    };
  } catch (error) {
    log.error("Failed to import Agent:", error);
    const apiError = toApiError(
      error,
      "Failed to import Agent, please try again later"
    );
    return {
      success: false,
      data: (error as any).detail ? { detail: (error as any).detail } : null,
      message: apiError.message,
      error: apiError,
    };
  }
};

/**
 * Clear NEW mark for an agent
 */
export const clearAgentNewMark = async (agentId: string | number) => {
  try {
    const url =
      typeof API_ENDPOINTS.agent.clearNew === "function"
        ? API_ENDPOINTS.agent.clearNew(agentId)
        : `${API_ENDPOINTS.agent.clearNew}/${agentId}`;
    const response = await fetch(url, {
      method: "PUT",
      headers: getAuthHeaders(),
    });

    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }

    const data = await response.json();
    return {
      success: true,
      data: data,
      message: "Agent NEW mark cleared successfully",
    };
  } catch (error) {
    log.error("Failed to clear agent NEW mark:", error);
    return {
      success: false,
      data: null,
      message: "Failed to clear agent NEW mark",
    };
  }
};

/**
 * check agent name/display_name duplication
 * @param payload name/displayName to check
 */
export const checkAgentNameConflictBatch = async (payload: {
  items: Array<{ name?: string; display_name?: string; agent_id?: number }>;
}) => {
  try {
    const response = await fetch(API_ENDPOINTS.agent.checkNameBatch, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify(payload),
    });

    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }

    const data = await response.json();
    return {
      success: true,
      data,
      message: "",
    };
  } catch (error) {
    log.error("Failed to check agent name conflict batch:", error);
    return {
      success: false,
      data: null,
      message: "agentConfig.agents.checkNameFailed",
    };
  }
};

/**
 * Generate unique copy names by appending a numeric suffix when the base
 * name/display_name already exists in the tenant. Mirrors the backend
 * import-link deduplication (base_1, base_2, ...).
 */
export const generateUniqueCopyName = async (
  baseName: string,
  baseDisplayName: string
): Promise<{ name: string; display_name: string }> => {
  let name = baseName;
  let displayName = baseDisplayName;

  // Probe at most 100 suffix candidates, matching the backend limit.
  for (let attempt = 0; attempt < 100; attempt++) {
    const result = await checkAgentNameConflictBatch({
      items: [{ name, display_name: displayName }],
    });
    if (!result.success || !Array.isArray(result.data)) {
      throw new Error("Failed to check agent name conflict");
    }
    const conflict = result.data[0];
    if (!conflict?.name_conflict && !conflict?.display_name_conflict) {
      return { name, display_name: displayName };
    }
    name = `${baseName}_${attempt + 1}`;
    displayName = `${baseDisplayName}_${attempt + 1}`;
  }
  throw new Error("Failed to generate unique agent name after max attempts");
};

export const regenerateAgentNameBatch = async (payload: {
  items: Array<{
    name: string;
    display_name?: string;
    task_description?: string;
    language?: string;
    agent_id?: number;
  }>;
}) => {
  try {
    const response = await fetch(API_ENDPOINTS.agent.regenerateNameBatch, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify(payload),
    });

    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }

    const data = await response.json();
    return {
      success: true,
      data,
      message: "",
    };
  } catch (error) {
    log.error("Failed to regenerate agent name batch:", error);
    return {
      success: false,
      data: null,
      message: "agentConfig.agents.regenerateNameFailed",
    };
  }
};

/**
 * search agent info by agent id
 * @param agentId agent id
 * @param tenantId optional tenant ID for filtering
 * @param versionNo optional version number (default 0 for current/draft version)
 * @returns agent detail info
 */
export const searchAgentInfo = async (
  agentId: number,
  tenantId?: string,
  versionNo?: number
) => {
  try {
    const url = tenantId
      ? `${API_ENDPOINTS.agent.searchInfo}?tenant_id=${encodeURIComponent(tenantId)}`
      : API_ENDPOINTS.agent.searchInfo;
    const response = await fetch(url, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        agent_id: agentId,
        version_no: versionNo ?? 0,
      }),
    });

    if (!response.ok) {
      // Keep the HTTP status so callers can distinguish a deleted Agent (404).
      const error = new Error(`Request failed: ${response.status}`) as Error & {
        status?: number;
      };
      error.status = response.status;
      throw error;
    }

    const data = await response.json();

    // convert backend data to frontend format
    const formattedAgent = {
      id: data.agent_id,
      enable_context_manager: data.enable_context_manager ?? true,
      name: data.name,
      display_name: data.display_name,
      description: data.description,
      author: data.author,
      author_cas_username: data.author_cas_username,
      icon_url: data.icon_url,
      model:
        data.model_name ||
        (Array.isArray(data.model_names) && data.model_names.length > 0
          ? data.model_names[0]
          : ""),
      model_ids: data.model_ids || (data.model_id ? [data.model_id] : []),
      model_names:
        data.model_names || (data.model_name ? [data.model_name] : []),
      max_step: data.max_steps,
      requested_output_tokens: data.requested_output_tokens ?? null,
      // v2.6.0: per-agent model params override (model_id -> { temperature, top_p, extra_params })
      model_params_override: data.model_params_override ?? null,
      is_main_agent: data.is_main_agent ?? true,
      prompt: data.prompt,
      business_description: data.business_description,
      business_logic_model_name: data.business_logic_model_name,
      business_logic_model_id: data.business_logic_model_id,
      provide_run_summary: data.provide_run_summary,
      is_a2a: data.is_a2a ?? false,
      verification_config: data.verification_config,
      enabled: data.enabled,
      is_available: data.is_available,
      unavailable_reasons: data.unavailable_reasons || [],
      sub_agent_id_list: data.sub_agent_id_list || [], // Add sub_agent_id_list
      sub_agent_relations: data.sub_agent_relations || [],
      external_sub_agent_id_list: data.external_sub_agent_id_list || [],
      group_ids: data.group_ids || [],
      ingroup_permission: data.ingroup_permission || "READ_ONLY",
      permission: data.permission, // Per-agent edit permission
      created_by: data.created_by ?? null,
      prompts_hidden: data.prompts_hidden === true,
      tools: data.tools
        ? data.tools.map((tool: any) => {
            const params =
              typeof tool.params === "string"
                ? JSON.parse(tool.params)
                : tool.params;
            return {
              id: String(tool.tool_id),
              name: tool.name,
              origin_name: tool.origin_name,
              description: tool.description,
              description_zh: tool.description_zh,
              source: tool.source,
              config_source: tool.config_source,
              is_skill_dependency_only: tool.is_skill_dependency_only === true,
              is_available: tool.is_available,
              usage: tool.usage,
              category: tool.category,
              protocol_title: tool.protocol_title,
              display_text: tool.display_text,
              display_text_editable: tool.display_text_editable === true,
              unavailable_reasons: Array.isArray(tool.unavailable_reasons)
                ? tool.unavailable_reasons
                : [],
              // Pass through `inputs` so the ToolTestPanel can parse runtime
              // input parameters when reopening a tool from the selected
              // tools list. Without this, the test panel falls back to
              // showing the config params (top_k, dataset_ids, etc.) and
              // hides the parsed-mode toggle button.
              inputs: tool.inputs,
              labels: Array.isArray(tool.labels)
                ? tool.labels
                : typeof tool.labels === "string"
                  ? (() => {
                      try {
                        const p = JSON.parse(tool.labels);
                        return Array.isArray(p) ? p : [];
                      } catch {
                        return [];
                      }
                    })()
                  : [],
              initParams: Array.isArray(params)
                ? canonicalKnowledgeToolParams(
                    params.map((param: any) => ({
                      name: param.name,
                      type: convertParamType(param.type),
                      required: !param.optional && !tool.configured_fields?.includes(param.name),
                      configured: tool.configured_fields?.includes(param.name),
                      value: param.default,
                      description: param.description,
                      description_zh: param.description_zh,
                      // Bind Pydantic Field constraints (ge/le/gt/lt/...) so the
                      // config modal can validate non-required numeric params.
                      constraints:
                        param.constraints &&
                        typeof param.constraints === "object" &&
                        Object.keys(param.constraints).length > 0
                          ? param.constraints
                          : undefined,
                    })),
                    tool.source === "local"
                      ? tool.origin_name || tool.name
                      : undefined
                  )
                : [],
            };
          })
        : [],
      skills: data.skills || [],
      greeting_message: data.greeting_message || "",
      example_questions: data.example_questions || [],
      current_version_no: data.current_version_no,
      allow_chat_metadata: data.allow_chat_metadata ?? false,
      enable_protocol_repair_retry: data.enable_protocol_repair_retry ?? false,
      enable_memory: data.enable_memory ?? true,
    };

    return {
      success: true,
      data: formattedAgent,
      message: "",
    };
  } catch (error) {
    log.error("Failed to get Agent details:", error);
    return {
      success: false,
      data: null,
      message: "agentConfig.agents.detailsFetchFailed",
      status: (error as { status?: number })?.status,
    };
  }
};

/**
 * fetch all available agents for chat
 * @returns list of available agents with agent_id, name, description, is_available
 */
export const fetchAllAgents = async () => {
  try {
    const response = await fetch(API_ENDPOINTS.agent.list, {
      headers: getAuthHeaders(),
    });
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }
    const data = await response.json();

    // convert backend data to frontend format
    const formattedAgents = data.map((agent: any) => ({
      agent_id: agent.agent_id,
      name: agent.name,
      display_name: agent.display_name || agent.name,
      description: agent.description,
      author: agent.author,
      author_cas_username: agent.author_cas_username,
      is_available: agent.is_available,
      is_new: agent.is_new || false,
    }));

    return {
      success: true,
      data: formattedAgents,
      message: "",
    };
  } catch (error) {
    log.error("Failed to get all Agent list:", error);
    return {
      success: false,
      data: [],
      message: "agentConfig.agents.listFetchFailed",
    };
  }
};

/**
 * Get agent call relationship tree including tools and sub-agents
 * @param agentId agent id
 * @returns agent call relationship tree structure
 */
export const fetchAgentCallRelationship = async (agentId: number) => {
  try {
    const response = await fetch(
      `${API_ENDPOINTS.agent.callRelationship}/${agentId}`,
      {
        headers: getAuthHeaders(),
      }
    );

    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }

    const data = await response.json();

    return {
      success: true,
      data: data,
      message: "",
    };
  } catch (error) {
    log.error("Failed to fetch agent call relationship:", error);
    return {
      success: false,
      data: null,
      message: "agentConfig.agents.callRelationshipFetchFailed",
    };
  }
};

/**
 * Check if agent field value exists in the current tenant
 * @param fieldValue value to check
 * @param fieldName field name to check
 * @param excludeAgentId optional agent id to exclude from the check
 * @returns check result with status
 */
const checkAgentField = async (
  fieldValue: string,
  fieldName: string,
  excludeAgentId?: number
): Promise<{ status: string; action?: string }> => {
  try {
    // Get all agents in current tenant
    const response = await fetch(API_ENDPOINTS.agent.list, {
      headers: getAuthHeaders(),
    });
    if (!response.ok) {
      throw new Error(`request failed: ${response.status}`);
    }
    const data = await response.json();

    // Check if agent field value already exists, excluding the specified agent if provided
    const existingAgent = data.find(
      (agent: any) =>
        agent[fieldName] === fieldValue &&
        (!excludeAgentId || agent.agent_id !== excludeAgentId)
    );

    if (existingAgent) {
      return { status: NAME_CHECK_STATUS.EXISTS_IN_TENANT };
    }
    return { status: NAME_CHECK_STATUS.AVAILABLE };
  } catch (error) {
    return { status: NAME_CHECK_STATUS.CHECK_FAILED };
  }
};

/**
 * Check if agent name exists in the current tenant
 * @param agentName agent name to check
 * @param excludeAgentId optional agent id to exclude from the check
 * @returns check result with status
 */
export const checkAgentName = async (
  agentName: string,
  excludeAgentId?: number
): Promise<{ status: string; action?: string }> => {
  return checkAgentField(agentName, "name", excludeAgentId);
};

/**
 * Check if agent display name exists in the current tenant
 * @param displayName agent display name to check
 * @param excludeAgentId optional agent id to exclude from the check
 * @returns check result with status
 */
export const checkAgentDisplayName = async (
  displayName: string,
  excludeAgentId?: number
): Promise<{ status: string; action?: string }> => {
  return checkAgentField(displayName, "display_name", excludeAgentId);
};

/**
 * Validate tool using /tool/validate endpoint
 * @param name tool name
 * @param source tool source
 * @param usage tool usage URL
 * @param inputs tool inputs
 * @param params tool configuration parameters
 * @returns validation result
 */
export const validateTool = async (
  name: string,
  source: string,
  usage: string,
  inputs: Record<string, any> | null = null,
  params: Record<string, any> | null = null,
  language: "zh" | "en" = "zh",
  binding?: { agentId: number; toolId: number }
) => {
  try {
    const requestBody = {
      ...(binding && {
        agent_id: binding.agentId,
        tool_id: binding.toolId,
        use_saved_config: true,
      }),
      name: name,
      source: source,
      usage: usage,
      inputs: inputs,
      params: params,
      language,
    };

    const response = await fetch(API_ENDPOINTS.tool.validate, {
      method: "POST",
      headers: {
        ...getAuthHeaders(),
        "Content-Type": "application/json",
      },
      body: JSON.stringify(requestBody),
    });

    const data = await response.json();

    if (response.ok === false) {
      return {
        valid: false,
        message: data.detail ?? data.message ?? response.statusText,
      };
    }
    return data;
  } catch (error) {
    log.error("Tool validation failed:", error);
    return {
      valid: false,
      message: "Network error occurred during validation",
      error: error instanceof Error ? error.message : String(error),
    };
  }
};

/**
 * Fetch all available skills for a specific tenant (used by super admin).
 * @param tenantId - Optional tenant ID. If not provided, fetches for the current user's tenant.
 * @returns list of skills with skill_id, name, description, source, etc.
 */
export const fetchSkills = async (
  tenantId?: string | null,
  view: import("@/types/skill").SkillListView = "full"
) => {
  try {
    const params = new URLSearchParams();
    if (tenantId) params.set("tenant_id", tenantId);
    if (view !== "full") params.set("view", view);
    const query = params.toString();
    const url = `${API_ENDPOINTS.skills.list}${query ? `?${query}` : ""}`;
    const response = await fetch(url, {
      headers: getAuthHeaders(),
    });
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }
    const data = await response.json();

    const skills = data.skills || data || [];

    const formattedSkills = skills.map((skill: any) => ({
      blocked_by_denylist: Boolean(skill.blocked_by_denylist),
      skill_id: Number(skill.skill_id),
      name: skill.name,
      description: skill.description || "",
      source: skill.source || "custom",
      tags: normalizeTags(skill.tags),
      content: skill.content || "",
      config_schemas: skill.config_schemas ?? null,
      config_values: skill.config_values ?? null,
      tool_name: skill.tool_name,
      tool_id: skill.tool_id,
      config_source: skill.config_source === "tool" ? "tool" as const : undefined,
      tool_ids: Array.isArray(skill.tool_ids) ? skill.tool_ids.map(Number) : [],
      group_ids: Array.isArray(skill.group_ids)
        ? skill.group_ids.map(Number)
        : [],
      ingroup_permission: skill.ingroup_permission ?? null,
      permission: skill.permission ?? "READ_ONLY",
      created_by: skill.created_by ?? null,
      updated_by: skill.updated_by ?? null,
      update_time: skill.update_time,
      create_time: skill.create_time,
    }));

    return {
      success: true,
      data: formattedSkills,
      message: "",
    };
  } catch (error) {
    log.error("Error fetching skill list:", error);
    return {
      success: false,
      data: [],
      message: "agentConfig.skills.fetchFailed",
    };
  }
};

/**
 * Fetch skill instances for an agent
 * @param agentId agent ID
 * @param versionNo version number (default 0 for draft)
 * @returns list of skill instances with enabled status
 */
export const fetchSkillInstances = async (
  agentId: number,
  versionNo: number = 0
) => {
  try {
    const url = `${API_ENDPOINTS.skills.instanceList}?agent_id=${agentId}&version_no=${versionNo}`;
    const response = await fetch(url, {
      headers: getAuthHeaders(),
    });
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }
    const data = await response.json();

    const instances = data.instances || data || [];

    const formattedInstances = instances.map((instance: any) => ({
      skill_id: String(instance.skill_id),
      enabled: instance.enabled ?? true,
      config_values: instance.config_values ?? null,
      skill_name: instance.skill_name,
      skill_description: instance.skill_description,
    }));

    return {
      success: true,
      data: formattedInstances,
      message: "",
    };
  } catch (error) {
    log.error("Error fetching skill instances:", error);
    return {
      success: false,
      data: [],
      message: "agentConfig.skills.instanceFetchFailed",
    };
  }
};

/**
 * Save (create/update) a skill instance for an agent
 * @param skillId skill ID
 * @param agentId agent ID
 * @param enabled whether the skill is enabled
 * @param versionNo version number (default 0 for draft)
 * @returns save result
 */
export async function fetchSkillInstanceConfig(
  skillId: number,
  agentId: number
): Promise<Pick<Skill, "tool_id" | "tool_name" | "config_schemas" | "config_source" | "config_values">> {
  const query = new URLSearchParams({
    skill_id: String(skillId),
    agent_id: String(agentId),
  });
  const response = await fetchWithErrorHandling(
    `${API_ENDPOINTS.skills.instance}?${query}`,
    { headers: getAuthHeaders() }
  );
  return response.json();
}

export const saveSkillInstance = async (
  skillId: number,
  agentId: number,
  enabled: boolean,
  versionNo: number = 0,
  params?: Record<string, any>
): Promise<{
  success: boolean;
  data: unknown;
  message: string;
  error?: ApiError;
}> => {
  try {
    const requestBody: Record<string, any> = {
      skill_id: skillId,
      agent_id: agentId,
      enabled: enabled,
      version_no: versionNo,
    };
    if (params !== undefined) {
      requestBody.config_values = params;
    }

    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.skills.instanceUpdate,
      {
        method: "POST",
        headers: {
          ...getAuthHeaders(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify(requestBody),
      }
    );

    const data = await response.json();

    return {
      success: true,
      data: data,
      message: "",
    };
  } catch (error) {
    log.error("Error saving skill instance:", error);
    const apiError = toApiError(error, "agentConfig.skills.saveFailed");
    return {
      success: false,
      data: null,
      message: apiError.message,
      error: apiError,
    };
  }
};

/**
 * Scan local skills and update the skill list in database
 * @returns scan result
 */
export const scanSkills = async () => {
  try {
    const response = await fetch(API_ENDPOINTS.skills.scan, {
      method: "GET",
      headers: getAuthHeaders(),
    });
    if (!response.ok) throw new Error();
    return { success: true, message: "Skill scan completed" };
  } catch (error) {
    log.error("Failed to scan skills:", error);
    return { success: false, message: "Failed to scan skills" };
  }
};

/**
 * Create a new skill
 * @param skillData skill data including name, description, source, tags, content, files
 * @returns created skill
 */
export const createSkill = async (skillData: {
  name: string;
  description?: string;
  source?: string;
  tags?: string[];
  content?: string;
  group_ids?: number[];
  ingroup_permission?: "EDIT" | "READ_ONLY" | "PRIVATE";
  grant?: GrantPayload;
  files?: Array<{ path: string; content: string }>;
}) => {
  try {
    const requestBody: Record<string, unknown> = {
      name: skillData.name,
      description: skillData.description || "",
      source: skillData.source || "custom",
      tags: normalizeTags(skillData.tags),
      content: skillData.content || "",
    };
    if (skillData.files && skillData.files.length > 0) {
      requestBody.files = skillData.files;
    }
    if (skillData.group_ids !== undefined) {
      requestBody.group_ids = skillData.group_ids;
    }
    if (skillData.ingroup_permission !== undefined) {
      requestBody.ingroup_permission = skillData.ingroup_permission;
    }
    if (skillData.grant !== undefined) requestBody.grant = skillData.grant;

    const response = await fetchWithErrorHandling(API_ENDPOINTS.skills.create, {
      method: "POST",
      headers: {
        ...getAuthHeaders(),
        "Content-Type": "application/json",
      },
      body: JSON.stringify(requestBody),
    });

    const data = await response.json();

    return {
      success: true,
      data: data,
      message: "",
      error: null,
    };
  } catch (error) {
    log.error("Error creating skill:", error);
    return {
      success: false,
      data: null,
      message:
        error instanceof Error ? error.message : "Failed to create skill",
      error,
    };
  }
};

/**
 * Update an existing skill
 * @param skillName skill name
 * @param skillData skill data to update
 * @returns updated skill
 */
export const updateSkill = async (
  skillName: string,
  skillData: {
    description?: string;
    source?: string;
    tags?: string[];
    content?: string;
    config_values?: Record<string, unknown>;
    group_ids?: number[];
    ingroup_permission?: "EDIT" | "READ_ONLY" | "PRIVATE";
    files?: Array<{ path: string; content: string }>;
    deleted_files?: string[];
  },
  tenantId?: string | null
) => {
  try {
    const requestBody: Record<string, any> = {};
    if (skillData.description !== undefined)
      requestBody.description = skillData.description;
    if (skillData.source !== undefined) requestBody.source = skillData.source;
    if (skillData.tags !== undefined)
      requestBody.tags = normalizeTags(skillData.tags);
    if (skillData.content !== undefined)
      requestBody.content = skillData.content;
    if (skillData.config_values !== undefined)
      requestBody.config_values = skillData.config_values;
    if (skillData.group_ids !== undefined)
      requestBody.group_ids = skillData.group_ids;
    if (skillData.ingroup_permission !== undefined)
      requestBody.ingroup_permission = skillData.ingroup_permission;
    if (skillData.files !== undefined) requestBody.files = skillData.files;
    if (skillData.deleted_files !== undefined)
      requestBody.deleted_files = skillData.deleted_files;

    const url = tenantId
      ? `${API_ENDPOINTS.skills.update(skillName)}?tenant_id=${encodeURIComponent(tenantId)}`
      : API_ENDPOINTS.skills.update(skillName);
    const response = await fetch(url, {
      method: "PUT",
      headers: {
        ...getAuthHeaders(),
        "Content-Type": "application/json",
      },
      body: JSON.stringify(requestBody),
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      throw new Error(errorData.detail || `Request failed: ${response.status}`);
    }

    const data = await response.json();

    return {
      success: true,
      data: data,
      message: "",
    };
  } catch (error) {
    log.error("Error updating skill:", error);
    return {
      success: false,
      data: null,
      message:
        error instanceof Error ? error.message : "Failed to update skill",
    };
  }
};

export const updateSkillById = async (
  skillId: number,
  skillData: {
    base_version_id?: number;
    expected_catalog_id?: number;
    name?: string;
    description?: string;
    source?: string;
    tags?: string[];
    content?: string;
    config_values?: Record<string, unknown>;
    group_ids?: number[];
    ingroup_permission?: "EDIT" | "READ_ONLY" | "PRIVATE";
    grant?: GrantPayload;
    files?: Array<{ path: string; content: string }>;
    deleted_files?: string[];
  },
  tenantId?: string | null
) => {
  try {
    const requestBody: Record<string, any> = {};
    requestBody.base_version_id = skillData.base_version_id;
    requestBody.expected_catalog_id = skillData.expected_catalog_id;
    if (skillData.name !== undefined) requestBody.name = skillData.name;
    if (skillData.description !== undefined)
      requestBody.description = skillData.description;
    if (skillData.source !== undefined) requestBody.source = skillData.source;
    if (skillData.tags !== undefined)
      requestBody.tags = normalizeTags(skillData.tags);
    if (skillData.content !== undefined)
      requestBody.content = skillData.content;
    if (skillData.config_values !== undefined)
      requestBody.config_values = skillData.config_values;
    if (skillData.group_ids !== undefined)
      requestBody.group_ids = skillData.group_ids;
    if (skillData.ingroup_permission !== undefined)
      requestBody.ingroup_permission = skillData.ingroup_permission;
    if (skillData.grant !== undefined) requestBody.grant = skillData.grant;
    if (skillData.files !== undefined) requestBody.files = skillData.files;
    if (skillData.deleted_files !== undefined)
      requestBody.deleted_files = skillData.deleted_files;

    const url = tenantId
      ? `${API_ENDPOINTS.skills.updateById(skillId)}?tenant_id=${encodeURIComponent(tenantId)}`
      : API_ENDPOINTS.skills.updateById(skillId);
    const response = await fetch(url, {
      method: "PUT",
      headers: {
        ...getAuthHeaders(),
        "Content-Type": "application/json",
      },
      body: JSON.stringify(requestBody),
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      throw new Error(errorData.detail || `Request failed: ${response.status}`);
    }

    const data = await response.json();

    return {
      success: true,
      data: data,
      message: "",
    };
  } catch (error) {
    log.error("Error updating skill by ID:", error);
    return {
      success: false,
      data: null,
      message:
        error instanceof Error ? error.message : "Failed to update skill",
    };
  }
};

export const fetchSkillById = async (
  skillId: number,
  tenantId?: string | null,
  latest = false
) => {
  try {
    let url = tenantId
      ? `${API_ENDPOINTS.skills.getById(skillId)}?tenant_id=${encodeURIComponent(tenantId)}`
      : API_ENDPOINTS.skills.getById(skillId);
    if (latest) url += (tenantId ? "&" : "?") + "latest=true";
    const response = await fetch(url, {
      headers: getAuthHeaders(),
    });

    if (latest && response.status === 403) throw new SkillFilesAccessDeniedError("Skill unavailable");
    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      throw new Error(errorData.detail || `Request failed: ${response.status}`);
    }

    const data = await response.json();
    return {
      success: true,
      data,
      message: "",
    };
  } catch (error) {
    log.error("Error fetching skill by ID:", error);
    if (latest && error instanceof SkillFilesAccessDeniedError) throw error;
    return {
      success: false,
      data: null,
      message: error instanceof Error ? error.message : "Failed to fetch skill",
    };
  }
};

/**
 * Create or update skill from file upload
 * @param skillName skill name (optional for new skill)
 * @param file file content
 * @param isUpdate whether this is an update operation
 * @returns created/updated skill
 */
export const createSkillFromFile = async (
  skillName: string | null,
  file: File | Blob,
  isUpdate: boolean = false,
  grant?: GrantPayload
) => {
  try {
    const formData = new FormData();
    formData.append("file", file);
    if (skillName) {
      formData.append("skill_name", skillName);
    }
    formData.append("source", "custom");
    if (grant !== undefined) formData.append("grant", JSON.stringify(grant));

    const endpoint =
      isUpdate && skillName
        ? API_ENDPOINTS.skills.updateUpload(skillName)
        : API_ENDPOINTS.skills.upload;

    const method = isUpdate ? "PUT" : "POST";

    // Don't set Content-Type for FormData - browser needs to set multipart/form-data with boundary
    const headers: Record<string, string> = {
      "User-Agent": "AgentFrontEnd/1.0",
    };

    const response = await fetchWithAuth(endpoint, {
      method: method,
      headers: headers,
      body: formData,
    });

    const data = await response.json();

    return {
      success: true,
      data: data,
      message: "",
      error: null,
    };
  } catch (error) {
    log.error("Error creating skill from file:", error);
    return {
      success: false,
      data: null,
      message:
        error instanceof Error
          ? error.message
          : "Failed to create skill from file",
      error,
    };
  }
};

/**
 * Search skills by name prefix for autocomplete
 * @param prefix name prefix to search
 * @param allSkills all available skills
 * @returns filtered skills matching the prefix
 */
export const searchSkillsByName = <T extends { name: string }>(
  prefix: string,
  allSkills: T[]
): T[] => {
  if (!prefix || prefix.trim() === "") {
    return [];
  }
  const lowerPrefix = prefix.toLowerCase();
  return allSkills
    .filter((skill) => skill.name.toLowerCase().startsWith(lowerPrefix))
    .slice(0, 10);
};

/**
 * Fetch skill directory structure (files and folders)
 * @param skillName skill name
 * @returns file/folder structure
 */
export type { SkillFileNode } from "@/types/skill";

export class SkillFilesAccessDeniedError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "SkillFilesAccessDeniedError";
  }
}

export const fetchSkillFiles = async (
  skillName: string
): Promise<SkillFileNode[]> => {
  try {
    const response = await fetch(API_ENDPOINTS.skills.files(skillName), {
      headers: getAuthHeaders(),
    });
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }
    const data = await response.json();
    if (data && typeof data === "object" && typeof data.content === "string") {
      throw new SkillFilesAccessDeniedError(data.content);
    }
    // SDK returns a single root object { name, type, children };
    // normalize to array so callers can always iterate over an array.
    if (Array.isArray(data)) {
      return data;
    }
    if (data && typeof data === "object" && "children" in data) {
      return [data];
    }
    return [];
  } catch (error) {
    if (error instanceof SkillFilesAccessDeniedError) {
      throw error;
    }
    log.error("Error fetching skill files:", error);
    return [];
  }
};

/**
 * Fetch skill file content
 * @param skillName skill name
 * @param filePath file path relative to skill directory
 * @returns file content
 */
export const getAgentByName = async (
  agentName: string
): Promise<{
  agent_id: number;
  latest_version_no: number | null;
} | null> => {
  try {
    const response = await fetch(API_ENDPOINTS.agent.byName(agentName), {
      method: "GET",
      headers: getAuthHeaders(),
    });
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status}`);
    }
    const data = await response.json();
    return {
      agent_id: data.agent_id,
      latest_version_no: data.latest_version_no ?? null,
    };
  } catch (error) {
    log.error("Error fetching agent by name:", error);
    return null;
  }
};

/**
 * Fetch skill file content
 * @param skillName skill name
 * @param filePath file path relative to skill directory
 * @returns file content
 */
export const fetchSkillFileContent = async (
  skillName: string,
  filePath: string
): Promise<{
  status: "readable" | "unsupported";
  content: string;
  encoding?: string;
}> => {
  const response = await fetch(
    API_ENDPOINTS.skills.fileContent(skillName, filePath),
    {
      headers: getAuthHeaders(),
    }
  );
  if (response.status === 415) {
    return { status: "unsupported", content: "" };
  }
  if (!response.ok) {
    throw new Error(`Request failed: ${response.status}`);
  }
  const data = await response.json();
  if (typeof data === "string") {
    return { status: "readable", content: data, encoding: "utf-8" };
  }
  return {
    status: data.status === "unsupported" ? "unsupported" : "readable",
    content: typeof data.content === "string" ? data.content : "",
    encoding: typeof data.encoding === "string" ? data.encoding : undefined,
  };
};

/**
 * Delete a specific file within a skill directory
 * @param skillName skill name
 * @param filePath file path relative to skill directory
 * @returns delete result
 */
export const deleteSkillTempFile = async (
  skillName: string,
  filePath: string
): Promise<boolean> => {
  try {
    const encodedPath = encodeURIComponent(filePath);
    const response = await fetch(
      `${API_ENDPOINTS.skills.deleteFile(skillName, encodedPath)}`,
      {
        method: "DELETE",
        headers: getAuthHeaders(),
      }
    );
    if (!response.ok) {
      log.warn(`Failed to delete skill temp file: ${response.status}`);
      return false;
    }
    return true;
  } catch (error) {
    log.error("Error deleting skill temp file:", error);
    return false;
  }
};

/**
 * Get skill configuration from config.yaml
 * @param skillName skill name
 * @returns skill config object or null
 */
/**
 * Fetch skill configuration (config.yaml)
 * @param skillName The skill name
 * @returns Parsed config object with temp_filename and progress info
 */
export const fetchSkillConfig = async (
  skillName: string
): Promise<Record<string, unknown> | null> => {
  try {
    const response = await fetch(
      `${API_ENDPOINTS.skills.fileContent(skillName, "config.yaml")}`,
      { headers: getAuthHeaders() }
    );
    if (!response.ok) {
      log.warn(`Failed to fetch skill config: ${response.status}`);
      return null;
    }
    const data = await response.json();
    const yamlContent = data.content;
    if (!yamlContent) return null;

    // Parse YAML string to object using js-yaml
    const parsed = yaml.load(yamlContent) as Record<string, unknown>;
    return parsed || null;
  } catch (error) {
    log.error("Error fetching skill config:", error);
    return null;
  }
};

/**
 * Delete a skill by name
 * @param skillName skill name to delete
 * @returns delete result
 */
export const deleteSkill = async (skillName: string) => {
  try {
    const response = await fetch(API_ENDPOINTS.skills.delete(skillName), {
      method: "DELETE",
      headers: getAuthHeaders(),
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      throw new Error(errorData.detail || `Request failed: ${response.status}`);
    }

    return {
      success: true,
      message: "",
    };
  } catch (error) {
    log.error("Error deleting skill:", error);
    return {
      success: false,
      message:
        error instanceof Error ? error.message : "Failed to delete skill",
    };
  }
};
