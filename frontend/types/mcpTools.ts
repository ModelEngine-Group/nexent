// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  FILTER_ALL,
  McpSource,
  type McpContainerStatus,
  type McpDeploymentType,
  type McpHealthStatus,
  type McpServiceStatus,
  type McpTransportType,
} from "@/const/mcpTools";
import type { GrantDraft, GrantPayload } from "@/types/resourceGrant";

export type FilterAll = typeof FILTER_ALL;

/** Source-filter for the main service list (all | local | registry | community). */
export type McpSourceFilter = McpSource | FilterAll;
/** Transport-filter for toolbars (all | http | sse | container). */
export type McpTransportFilter = McpTransportType | FilterAll;

export interface RegistryServerPayload {
  name: string;
  version?: string;
  description?: string;
  websiteUrl?: string;
  repository?: {
    url?: string;
    source?: string;
    id?: string;
  };
  remotes: Array<{
    type: string;
    url: string;
    variables?: Record<string, unknown>;
    headers?: Array<{
      name?: string;
      description?: string;
      isRequired?: boolean;
      isSecret?: boolean;
      format?: string;
      value?: string;
      default?: string;
      placeholder?: string;
      choices?: string[];
      variables?: Record<string, unknown>;
      [key: string]: unknown;
    }>;
    [key: string]: unknown;
  }>;
  packages: Array<{
    registryType?: string;
    identifier?: string;
    version?: string;
    runtimeHint?: string;
    transport?: {
      type?: string;
      url?: string;
      headers?: unknown;
      variables?: unknown;
      [key: string]: unknown;
    };
    environmentVariables?: unknown;
    runtimeArguments?: unknown;
    [key: string]: unknown;
  }>;
  [key: string]: unknown;
}

export interface RegistryMcpCard {
  server: RegistryServerPayload;
  _meta?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface RegistryRemoteVariable {
  key: string;
  formKey?: string;
  label?: string;
  description?: string;
  format?: string;
  default?: string;
  placeholder?: string;
  value?: string;
  isRequired?: boolean;
  isSecret?: boolean;
  choices?: string[];
  variables?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface RegistryPackageArgumentInput {
  key: string;
  formKey: string;
  label: string;
  type: "named" | "positional";
  name?: string;
  valueHint?: string;
  description?: string;
  format?: string;
  default?: string;
  value?: string;
  isRequired?: boolean;
  isSecret?: boolean;
  isRepeated?: boolean;
}

export interface RegistryQuickAddOption {
  key: string;
  sourceType: "remote" | "package";
  sourceLabel: string;
  transportType: McpTransportType;
  serverUrl?: string;
  remoteVariables?: RegistryRemoteVariable[];
  remoteHeaders?: RegistryRemoteVariable[];
  unsupportedRequiredHeaders?: string[];
  packageRuntimeHint?: string;
  packageEnvironmentVariables?: RegistryRemoteVariable[];
  packageTransportHeaders?: RegistryRemoteVariable[];
  packageTransportVariables?: RegistryRemoteVariable[];
  packageRuntimeArguments?: RegistryPackageArgumentInput[];
  packageArguments?: RegistryPackageArgumentInput[];
  packageIdentifier?: string;
  packageRegistryType?: string;
  packageEnvTemplate?: Record<string, string>;
}

export interface CommunityMcpCard {
  publishedAt?: string | null;
  communityId?: number;
  marketId?: number;
  reviewId?: number;
  sourceMcpId?: number;
  name: string;
  version?: string;
  description: string;
  content?: string;
  status: string;
  createdAt: string;
  updatedAt?: string;
  remotes: Array<{ type: string; url: string }>;
  packages: Array<Record<string, unknown>>;
  source?: McpSource.COMMUNITY;
  transportType: McpTransportType;
  serverUrl: string;
  configJson?: Record<string, unknown>;
  registryJson?: Record<string, unknown>;
  tags?: string[];
  authorName?: string;
  authorDisplayName?: string;
  authorCasUsername?: string | null;
  rating?: number;
  installCount?: number;
  deploymentType?: McpDeploymentType;
  reviewStatus?: "pending" | "approved" | "rejected" | "offline";
  reviewType?: "initial_listing" | "version_update";
  previousVersion?: string;
  pendingVersion?: string;
  groupIds?: string;
  ingroupPermission?: "EDIT" | "READ_ONLY" | "PRIVATE";
  canTakeDown?: boolean;
  sharedFields?: Record<string, boolean>;
  authorizationToken?: string;
  customHeaders?: Record<string, string>;
  containerPort?: number;
}

export interface McpServiceItem {
  latest_review?: {
    review_id: string;
    status: "pending_review" | "approved" | "rejected";
  } | null;
  mcpId: number;
  containerId?: string;
  containerPort?: number;
  name: string;
  authorDisplayName?: string;
  description: string;
  source: McpSource;
  enabled: McpServiceStatus;
  updatedAt: string;
  createTime: string;
  tags: string[];
  transportType: McpTransportType;
  serverUrl: string;
  version?: string;
  registryJson?: Record<string, unknown>;
  configJson?: Record<string, unknown>;
  tools: string[];
  healthStatus: McpHealthStatus;
  containerStatus?: McpContainerStatus;
  authorizationToken?: string;
  customHeaders?: Record<string, string>;
  isListedInRepository?: boolean;
  communityId?: number;
  marketId?: number;
  deploymentType?: McpDeploymentType;
  reviewStatus?: "pending" | "approved" | "rejected" | "offline";
  reviewType?: "initial_listing" | "version_update";
  permission?: "EDIT" | "READ_ONLY";
  groupIds?: string;
  ingroupPermission?: "EDIT" | "READ_ONLY" | "PRIVATE";
  sharedFields?: Record<string, boolean>;
  sslVerify?: boolean;
}

/** Wire shape returned by the existing MCP server-list adapter. */
export interface McpServerListRecord {
  latest_review?: {
    review_id: string;
    status: "pending_review" | "approved" | "rejected";
  } | null;
  mcp_id: number;
  service_name: string;
  author_display_name?: string | null;
  mcp_url: string;
  ssl_verify?: boolean;
  description: string;
  source: McpSource;
  enabled: boolean;
  status: boolean;
  update_time: string;
  create_time: string;
  container_id?: string | null;
  container_port?: number | null;
  tags?: string[];
  registry_json?: (Record<string, unknown> & { _toolNames?: string[] }) | null;
  config_json?: Record<string, unknown> | null;
  container_status?: McpContainerStatus;
  authorization_token?: string;
  custom_headers?: Record<string, string> | null;
  version?: string | null;
  market_id?: number | null;
  is_listed_in_repository?: boolean;
  permission?: McpServiceItem["permission"];
  group_ids?: string;
  ingroup_permission?: McpServiceItem["ingroupPermission"];
  shared_fields?: Record<string, boolean>;
}

export interface McpTagStat {
  tag: string;
  count: number;
}

export interface AddMcpServicePayload {
  name: string;
  description: string;
  source: McpSource;
  //transport_type: McpTransportType;
  server_url: string;
  tags?: string[];
  authorization_token?: string;
  custom_headers?: Record<string, string>;
  container_config?: Record<string, unknown>;
  container_port?: number;
  config_json?: Record<string, unknown>;
  version?: string;
  registry_json?: Record<string, unknown>;
  enabled?: boolean;
  market_id?: number;
  grant?: GrantPayload;
  shared_fields?: Record<string, boolean>;
  skip_health_check?: boolean;
  ssl_verify?: boolean;
}

export interface UpdateMcpServicePayload {
  mcp_id: number;
  name: string;
  description: string;
  server_url: string;
  tags?: string[];
  authorization_token?: string;
  custom_headers?: Record<string, string>;
  config_json?: Record<string, unknown>;
  version?: string;
  community_id?: number;
  /**
   * The grants the editor confirmed. Left out when the caller did not change
   * them, so the service keeps its stored grants.
   */
  grant?: GrantPayload;
  shared_fields?: Record<string, boolean>;
  ssl_verify?: boolean;
}

export interface ToggleMcpServicePayload {
  mcp_id: number;
  enabled: boolean;
}

export interface HealthcheckMcpServicePayload {
  mcp_id: number;
}

/** One MCP server entry under `mcpServers` for container-based add-from-config. */
export interface McpContainerServerEntry {
  command: string;
  args: string[];
  env?: Record<string, string>;
}

/** Root JSON shape for container add-from-config (`parseContainerMcpConfigJson`). */
export interface McpContainerConfigPayload {
  mcpServers: Record<string, McpContainerServerEntry>;
}

// ---------------------------------------------------------------------------
// Feature-local draft interfaces
// ---------------------------------------------------------------------------

/**
 * Form state owned by the local-add section. Components manage this directly;
 * the shared shape makes it easy to pass the whole draft into a submit helper.
 */
export interface LocalAddMcpDraft {
  name: string;
  description?: string;
  deploymentType?: McpDeploymentType;
  transportType: McpTransportType;
  serverUrl: string;
  authorizationToken?: string;
  customHeaders?: string;
  openApiJson?: string;
  containerConfigJson: string;
  containerPort?: number;
  uploadImageFile?: File | null;
  tags: string[];
  version?: string;
  /** The grant confirmed in the shared grant dialog; absent when none was set. */
  grant?: GrantDraft;
  sharedFields?: Record<string, boolean>;
  sslVerify?: boolean;
}

/**
 * Form state for the community quick-add confirmation modal.
 */
export interface CommunityQuickAddDraft {
  name: string;
  description?: string;
  transportType: McpTransportType;
  serverUrl: string;
  authorizationToken?: string;
  customHeaders?: string;
  containerConfigJson?: string;
  containerPort?: number;
  tags: string[];
  version?: string;
  registryJson?: Record<string, unknown>;
}
