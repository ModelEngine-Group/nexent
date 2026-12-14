// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/** Copied catalog entries are references, not a formal supported-model list. */
export interface AtomicProfileSummary {
  key: string;
  name: string;
  revision: string;
  catalog_kind: "model" | "provider";
  qualification: "reference_only";
  family?: string | null;
  endpoint_hints?: string[];
  suggested_base_url?: string;
  configuration?: Pick<
    ModelProfileDraftResponse,
    "capabilities" | "field_specs" | "parameter_values"
  >;
}

export interface ProfileListRequest {
  query?: string;
  family?: string;
  page?: number;
  page_size?: number;
}

export interface ProfileListResponse {
  catalog_revision: string;
  items: AtomicProfileSummary[];
  total: number;
  page: number;
  page_size: number;
}

export interface ProfileProtocolReference {
  ref: string;
  version: number;
}

export interface ProfileProtocolsResponse {
  items: ProfileProtocolReference[];
  authentication_schemes: ProfileProtocolReference[];
}

export interface ModelProfileSelection {
  key: string;
  revision: string;
}

export interface ModelProfileProviderInfo {
  base_url: string;
  provider_id?: string | null;
  ssl_verify?: boolean;
  timeout_seconds?: number;
  concurrency_limit?: number | null;
}

export type ThinkingDegreeMode = "default" | "effort" | "budget_tokens";

export type ThinkingControlFormat =
  "profile_default" | "enable_thinking" | "thinking_type" | "chat_template";

export interface ModelProfileDraftRequest {
  native_tool_call_supported?: boolean;
  thinking_control?: ThinkingControlFormat;
  thinking_mode?: ThinkingDegreeMode;
  selection_mode?: "auto" | "manual";
  model_profile?: ModelProfileSelection | null;
  provider_profile?: ModelProfileSelection | null;
  catalog_revision?: string | null;
  provider_info: ModelProfileProviderInfo;
  request_model_id: string;
  display_name?: string | null;
  protocol_id?: "openai_chat_completions";
  authentication_scheme?: "bearer_token_v1" | "no_auth_v1";
  context_limits?: Partial<ModelOutletProfile["capabilities"]["context"]>;
  context_configuration?: {
    output_reserve_tokens?: number | null;
    tokenizer_family?: string | null;
  };
  parameter_values?: Record<string, unknown>;
  http_headers?: Record<string, string>;
  extra_api_parameters?: Array<{ path: string; value: unknown }>;
}

export interface ModelParameterRule {
  source?: { ref: string; [key: string]: unknown };
  key: string;
  schema: Record<string, unknown>;
  visible: boolean;
  editable: boolean;
  required: boolean;
  allowed_scopes: Array<"outlet" | "conversation">;
  ui_group: string;
  default_value?: unknown;
  fixed_value?: unknown;
  condition?: Record<string, unknown> | null;
}

export interface ModelProfileDraftResponse {
  matched_profile?: boolean;
  catalog_revision: string;
  candidates: { models: string[]; providers: string[] };
  selected: { model: string | null; provider: string | null };
  field_specs: ModelParameterRule[];
  parameter_values: Record<string, unknown>;
  capabilities: Record<string, unknown>;
  instruction_mapping: Record<string, unknown>;
  conflicts: Array<{ category: string; field: string }>;
}

export interface ModelOutletCreateRequest extends ModelProfileDraftRequest {
  grant?: import("./resourceGrant").GrantPayload;
  connect_status?: "available" | "unavailable" | null;
  api_key?: string | null;
}

export interface ModelOutletProfile {
  provenance?: {
    atomic_refs?: {
      model?: { key: string; revision?: string } | null;
      provider?: { key: string; revision?: string } | null;
    };
    provider_metadata?: {
      operator_thinking?: { preset?: ThinkingControlFormat };
      operator_thinking_degree?: { mode?: ThinkingDegreeMode };
      [key: string]: unknown;
    };
  };
  identity: {
    display_name: string;
    request_model_id: string;
    provider_id: string;
  };
  connection: {
    base_url: string;
    ssl_verify: boolean;
    timeout_seconds: number;
    concurrency_limit: number | null;
  };
  capabilities: {
    tools?: { status: "supported" | "unsupported" | "unknown" };
    reasoning?: {
      status: "supported" | "unsupported" | "unknown";
      can_disable?: boolean | null;
    };
    sampling?: {
      top_p?: { status: "supported" | "unsupported" | "unknown" };
    };
    context: {
      combined_window: number | null;
      input_limit: number | null;
      output_limit: number | null;
    };
  };
  context_configuration: {
    output_reserve_tokens: number | null;
    tokenizer_family: string | null;
    capacity_source: string | null;
    capability_profile_version: string | null;
  };
  parameter_values: Record<string, unknown>;
  parameter_rules: ModelParameterRule[];
  extra_api_parameters: Array<{ path: string; value: unknown }>;
  [key: string]: unknown;
}

export interface ModelOutletResponse {
  model_id: number;
  config_revision: number;
  has_credential: boolean;
  http_header_names?: string[];
  profile: ModelOutletProfile;
  field_specs?: ModelParameterRule[];
}

/** Omission preserves a value; delete_parameters explicitly removes it. */
export interface ModelOutletPatchRequest {
  grant?: import("./resourceGrant").GrantPayload;
  native_tool_call_supported?: boolean;
  reset_parameters?: boolean;
  profile_selection?: {
    catalog_revision: string;
    model_profile: ModelProfileSelection | null;
    provider_profile: ModelProfileSelection | null;
  };
  request_model_id?: string;
  connect_status?: "available" | "unavailable" | null;
  thinking_control?: ThinkingControlFormat;
  thinking_mode?: ThinkingDegreeMode;
  expected_revision: number;
  parameter_values?: Record<string, unknown>;
  delete_parameters?: string[];
  connection?: Partial<ModelOutletProfile["connection"]>;
  display_name?: string;
  context_limits?: Partial<ModelOutletProfile["capabilities"]["context"]>;
  context_configuration?: Partial<ModelOutletProfile["context_configuration"]>;
  api_key?: string | null;
  http_headers?: Record<string, string | null>;
  extra_api_parameters?: Array<{ path: string; value: unknown }>;
}

export type ModelOutletValidationRequest =
  | {
      outlet_id: number;
      expected_revision?: number;
      patch?: ModelOutletPatchRequest;
      draft?: never;
    }
  | {
      draft: ModelOutletCreateRequest;
      outlet_id?: never;
      expected_revision?: never;
    };

export interface ModelOutletValidationResponse {
  ok: boolean;
  error: {
    category: string;
    diagnostic_code?: string;
    message_source?: "system" | "provider";
    messages?: { en?: string; zh?: string };
    message?: string;
    scope?: "connection" | "model";
    request_id?: string;
    http_status?: number;
    parameter?: string;
  } | null;
  check_scope: "connection_only";
  model_id: number | null;
  config_revision: number;
}

export interface ConversationModelPreferenceView {
  reasoning_status?: "supported" | "unsupported" | "unknown";
  reasoning_can_disable?: boolean | null;
  output_limit?: number | null;
  config_revision: number;
  parameter_values: Record<string, unknown>;
  defaults: Record<string, unknown>;
  field_specs: ModelParameterRule[];
  issues: Array<{ category: string; field: string }>;
}
