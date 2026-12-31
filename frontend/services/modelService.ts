// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import type { GrantPayload } from "@/types/resourceGrant";
import { t as translate } from "i18next";

import { API_ENDPOINTS } from "./api";

import {
  ModelOption,
  ModelType,
  ModelConnectStatus,
  ModelValidationResponse,
  ModelSource,
  CapacitySuggestion,
  CapacityCoverage,
  ModelCatalogProviderInfo,
  ModelCatalogModelEntry,
  ModelCatalogProfile,
  ModelCatalogFullPayload,
  InferenceFieldSpecsByType,
  ReasoningCapability,
  ReasoningEffort,
} from "@/types/modelConfig";

import { getAuthHeaders } from "@/lib/auth";
import { handleSessionExpired } from "@/lib/session";
import { STATUS_CODES } from "@/const/auth";
import {
  MODEL_TYPES,
  MODEL_SOURCES,
  MODEL_PROVIDER_KEYS,
  PROVIDER_HINTS,
  PROVIDER_ICON_MAP,
  DEFAULT_PROVIDER_ICON,
  OFFICIAL_PROVIDER_ICON,
  ModelProviderKey,
} from "@/const/modelConfig";
import log from "@/lib/logger";
import { runModelCheck } from "@/lib/modelCheckQueue";

const mapOutletStateFromApi = (model: Record<string, unknown>) => ({
  profileSchemaVersion: model.profile_schema_version as number | undefined,
  configRevision: model.config_revision as number | undefined,
  migrationStatus: model.migration_status as ModelOption["migrationStatus"],
  migrationReviewRequired: model.migration_review_required as
    boolean | undefined,
  migrationDetails: model.migration_details as ModelOption["migrationDetails"],
  migrationDiagnostic:
    model.migration_diagnostic as ModelOption["migrationDiagnostic"],
});

const mapCapacityFieldsFromApi = (model: any) => ({
  ...mapOutletStateFromApi(model),
  contextWindowTokens: model.context_window_tokens,
  maxInputTokens: model.max_input_tokens,
  maxOutputTokens: model.max_output_tokens,
  defaultOutputReserveTokens: model.default_output_reserve_tokens,
  tokenizerFamily: model.tokenizer_family,
  capacitySource: model.capacity_source,
  capabilityProfileVersion: model.capability_profile_version,
});

const buildCapacityRequestBody = (model: {
  contextWindowTokens?: number;
  maxInputTokens?: number;
  maxOutputTokens?: number;
  defaultOutputReserveTokens?: number;
  tokenizerFamily?: string;
  capacitySource?: string;
  acceptedSuggestionMatchKind?: string;
  acceptedCapabilityProfileVersion?: string;
}) => ({
  ...(model.contextWindowTokens !== undefined
    ? { context_window_tokens: model.contextWindowTokens }
    : {}),
  ...(model.maxInputTokens !== undefined
    ? { max_input_tokens: model.maxInputTokens }
    : {}),
  ...(model.maxOutputTokens !== undefined
    ? { max_output_tokens: model.maxOutputTokens }
    : {}),
  ...(model.defaultOutputReserveTokens !== undefined
    ? { default_output_reserve_tokens: model.defaultOutputReserveTokens }
    : {}),
  ...(model.tokenizerFamily !== undefined
    ? { tokenizer_family: model.tokenizerFamily }
    : {}),
  ...(model.capacitySource !== undefined
    ? { capacity_source: model.capacitySource }
    : {}),
  // W11 accept-signal: audit-only fields the app layer pops before the
  // service write so model_capacity_suggestion_accept_total can count
  // accepted catalog matches.
  ...(model.acceptedSuggestionMatchKind !== undefined
    ? { accepted_suggestion_match_kind: model.acceptedSuggestionMatchKind }
    : {}),
  ...(model.acceptedCapabilityProfileVersion !== undefined
    ? {
        accepted_capability_profile_version:
          model.acceptedCapabilityProfileVersion,
      }
    : {}),
});

/**
 * Build snake_case request body fragments for v2.6.0 inference params
 * (temperature / top_p / extra_params). Used by add/update/batch paths
 * so the new advanced-settings fields flow through consistently.
 *
 * Accepts both camelCase (topP / extraParams, from ModelOption-style input)
 * and snake_case (top_p / extra_params, from buildInferenceParamsPayload output)
 * so callers don't need to convert between the two.
 */
/** First defined value among the arguments, or undefined. */
const firstDefined = <T>(...values: (T | undefined)[]): T | undefined => {
  for (const value of values) {
    if (value !== undefined) {
      return value;
    }
  }
  return undefined;
};

const buildInferenceParamsRequestBody = (model: {
  temperature?: number | null;
  topP?: number | null;
  top_p?: number | null;
  extraParams?: Record<string, unknown>;
  extra_params?: Record<string, unknown>;
}) => {
  const topP = firstDefined(model.topP, model.top_p);
  const extraParams = firstDefined(model.extraParams, model.extra_params);
  return {
    ...(model.temperature !== undefined
      ? { temperature: model.temperature }
      : {}),
    ...(topP !== undefined ? { top_p: topP } : {}),
    ...(extraParams !== undefined ? { extra_params: extraParams } : {}),
  };
};

/**
 * Map v2.6.0 inference params (temperature / top_p / extra_params) from
 * the snake_case API response into the camelCase ModelOption shape.
 * Returns an empty object when the underlying fields are absent so it
 * can be spread safely into any model mapper.
 */
const mapInferenceParamsFromApi = (model: any) => ({
  temperature: model.temperature,
  topP: model.top_p,
  effectiveSampling: model.effective_sampling,
  extraParams: model.extra_params,
  enableThinking:
    model.extra_params?.enable_thinking === true ||
    (model.extra_params?.enable_thinking === undefined &&
      (typeof model.extra_params?.reasoning_effort === "string" ||
        typeof model.extra_params?.reasoning_budget_tokens === "number")),
  defaultReasoningEffort:
    typeof model.extra_params?.reasoning_effort === "string" &&
    [
      "auto",
      "none",
      "minimal",
      "low",
      "medium",
      "high",
      "xhigh",
      "max",
    ].includes(model.extra_params.reasoning_effort)
      ? (model.extra_params.reasoning_effort as ReasoningEffort)
      : undefined,
});

const mapCapacitySuggestionFromApi = (
  suggestion: any
): CapacitySuggestion | null => {
  if (!suggestion) return null;
  return {
    suggestions: suggestion.suggestions
      ? {
          contextWindowTokens: suggestion.suggestions.context_window_tokens,
          maxInputTokens: suggestion.suggestions.max_input_tokens,
          maxOutputTokens: suggestion.suggestions.max_output_tokens,
          defaultOutputReserveTokens:
            suggestion.suggestions.default_output_reserve_tokens,
          tokenizerFamily: suggestion.suggestions.tokenizer_family,
        }
      : null,
    reasoningCapability: (suggestion.reasoning_capability ?? undefined) as
      ReasoningCapability | undefined,
    matchKind: suggestion.match_kind,
    matchConfidence: suggestion.match_confidence,
    matchExplanation: suggestion.match_explanation || "",
    suggestedProvider: suggestion.suggested_provider,
    canonicalModelName: suggestion.canonical_model_name,
    capabilityProfileVersion: suggestion.capability_profile_version,
    capacitySourceOnAccept: suggestion.capacity_source_on_accept,
  };
};

const mapCapacityCoverageFromApi = (coverage: any): CapacityCoverage => ({
  totalLlmVlm: coverage?.total_llm_vlm || 0,
  bareCount: coverage?.bare_count || 0,
  bareModels: (coverage?.bare_models || []).map((model: any) => ({
    modelId: model.model_id,
    modelName: model.model_name,
    modelFactory: model.model_factory,
    modelType: model.model_type,
    maxTokens: model.max_tokens,
    suggestionAvailable: Boolean(model.suggestion_available),
  })),
});

type ModelConnectivityResult = {
  connectivity: boolean;
  modelName?: string;
  error?: string;
};

// Error class
export class ModelError extends Error {
  constructor(
    message: string,
    public code?: number
  ) {
    super(message);
    this.name = "ModelError";
    // Override the stack property to only return the message
    Object.defineProperty(this, "stack", {
      get: function () {
        return this.message;
      },
    });
  }

  // Override the toString method to only return the message
  toString() {
    return this.message;
  }
}

// Any 401 from a modelService request triggers the session-expired redirect,
// so token-expiry handling is uniform across all methods.
const authedFetch = async (
  input: RequestInfo | URL,
  init?: RequestInit
): Promise<Response> => {
  const response = await globalThis.fetch(input, init);
  if (response.status === 401) handleSessionExpired();
  return response;
};

// True for a modelService error caused by an expired session (HTTP 401).
export const isSessionExpiredError = (error: unknown): boolean =>
  error instanceof ModelError && error.code === 401;

type ExistingModelForDuplicateCheck = {
  displayName: string;
  type?: ModelType;
};

const mapExistingModelForDuplicateCheck = (
  model: any
): ExistingModelForDuplicateCheck => ({
  displayName: String(model.display_name || model.model_name || "").trim(),
  type: model.model_type as ModelType | undefined,
});

// Model service
export const modelService = {
  // Get all models (unified method)
  getAllModels: async (): Promise<ModelOption[]> => {
    try {
      const response = await authedFetch(API_ENDPOINTS.model.customModelList, {
        headers: getAuthHeaders(),
      });
      const result = await response.json();

      if (response.status === STATUS_CODES.SUCCESS && result.data) {
        return result.data.map((model: any) => ({
          id: model.model_id,
          name: model.model_name,
          type: model.model_type as ModelType,
          maxTokens: model.max_tokens || 0,
          source: model.model_factory as ModelSource,
          // Model-management responses never include the stored API key.
          // The key is only needed when creating or explicitly changing a
          // model, so keep the client-side field empty for edit forms.
          apiKey: "",
          hasApiKey:
            model.has_api_key ?? model.has_credential ?? Boolean(model.api_key),
          hasAccessToken: model.has_access_token ?? Boolean(model.access_token),
          apiUrl: model.base_url,
          displayName: model.display_name || model.model_name,
          grantScope: model.grant_scope,
          grantGroupNames: model.grant_group_names,
          connect_status:
            (model.connect_status as ModelConnectStatus) || "not_detected",
          expectedChunkSize: model.expected_chunk_size,
          maximumChunkSize: model.maximum_chunk_size,
          chunkingBatchSize: model.chunk_batch,
          ...mapCapacityFieldsFromApi(model),
          // v2.6.0 inference params (model-level defaults)
          ...mapInferenceParamsFromApi(model),
          reasoningCapability: model.reasoning_capability ?? undefined,
          supportToolCalls:
            model.support_tool_calls ?? model.supportToolCalls ?? undefined,
          // STT specific fields
          modelAppid: model.model_appid,
          accessToken: "",
          timeoutSeconds: model.timeout_seconds,
          concurrencyLimit: model.concurrency_limit,
        }));
      }
      return [];
    } catch (error) {
      log.warn("Failed to load models:", error);
      return [];
    }
  },

  // Read every existing model strictly before a create preflight. Unlike the
  // general list methods, this method must surface read failures so callers do
  // not fall through to a create request without duplicate validation.
  getExistingModelsForDuplicateCheck: async (
    tenantId?: string
  ): Promise<ExistingModelForDuplicateCheck[]> => {
    if (!tenantId) {
      const response = await authedFetch(API_ENDPOINTS.model.customModelList, {
        headers: getAuthHeaders(),
      });
      const result = await response.json();
      if (
        response.status !== STATUS_CODES.SUCCESS ||
        !Array.isArray(result.data)
      ) {
        throw new ModelError(
          result.detail || result.message || "Failed to load model names",
          response.status
        );
      }
      return result.data.map(mapExistingModelForDuplicateCheck);
    }

    const models: ExistingModelForDuplicateCheck[] = [];
    const pageSize = 100;
    let page = 1;
    let totalPages = 1;

    while (page <= totalPages) {
      const response = await authedFetch(API_ENDPOINTS.model.manageModelList, {
        method: "POST",
        headers: {
          ...getAuthHeaders(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          tenant_id: tenantId,
          page,
          page_size: pageSize,
        }),
      });
      const result = await response.json();
      const data = result.data;
      if (
        response.status !== STATUS_CODES.SUCCESS ||
        !data ||
        !Array.isArray(data.models)
      ) {
        throw new ModelError(
          result.detail || result.message || "Failed to load model names",
          response.status
        );
      }

      models.push(...data.models.map(mapExistingModelForDuplicateCheck));
      const total = Number(data.total) || models.length;
      totalPages = Number(data.total_pages) || Math.ceil(total / pageSize);
      page += 1;
    }

    return models;
  },

  // Legacy methods for backward compatibility (will be removed after refactoring)
  getOfficialModels: async (): Promise<ModelOption[]> => {
    const allModels = await modelService.getAllModels();
    return allModels.filter((model) => model.source === "modelengine");
  },

  getCustomModels: async (): Promise<ModelOption[]> => {
    const allModels = await modelService.getAllModels();
    return allModels.filter((model) => model.source !== "modelengine");
  },

  // Add custom model
  addCustomModel: async (model: {
    grant?: GrantPayload;
    name: string;
    type: ModelType;
    url: string;
    apiKey: string;
    maxTokens: number;
    displayName?: string;
    expectedChunkSize?: number;
    maximumChunkSize?: number;
    chunkingBatchSize?: number;
    // STT specific fields
    modelFactory?: string;
    modelAppid?: string;
    accessToken?: string;
    timeoutSeconds?: number;
    concurrencyLimit?: number;
    contextWindowTokens?: number;
    maxInputTokens?: number;
    maxOutputTokens?: number;
    defaultOutputReserveTokens?: number;
    tokenizerFamily?: string;
    capacitySource?: string;
    acceptedSuggestionMatchKind?: string;
    acceptedCapabilityProfileVersion?: string;
    // Connectivity status verified by the add-dialog probe. Sent so the newly
    // created record reflects the just-verified result instead of resetting
    // to not_detected (backend: connect_status = payload or NOT_DETECTED).
    connectStatus?: ModelConnectStatus;
    // v2.6.0 inference params
    temperature?: number | null;
    topP?: number | null;
    extraParams?: Record<string, unknown>;
    // Batch-import flow control: rows marked here leave default-model slots
    // untouched; the batch finalize call (backfillDefaults) runs the
    // auto-configuration once for the whole batch.
    skipDefaultBackfill?: boolean;
  }): Promise<any> => {
    try {
      const requestBody: any = {
        grant: model.grant,
        model_repo: "",
        model_name: model.name,
        model_type: model.type,
        base_url: model.url,
        api_key: model.apiKey,
        max_tokens: model.maxTokens,
        display_name: model.displayName,
        connect_status: model.connectStatus,
        expected_chunk_size: model.expectedChunkSize,
        maximum_chunk_size: model.maximumChunkSize,
        chunk_batch: model.chunkingBatchSize,
        timeout_seconds: model.timeoutSeconds,
        concurrency_limit: model.concurrencyLimit,
        ...buildCapacityRequestBody(model),
        ...buildInferenceParamsRequestBody(model),
      };

      if (model.skipDefaultBackfill) {
        requestBody.skip_default_backfill = true;
      }

      // Add STT specific fields
      if (model.modelFactory) {
        requestBody.model_factory = model.modelFactory;
      }
      if (model.modelAppid) {
        requestBody.model_appid = model.modelAppid;
      }
      if (model.accessToken) {
        requestBody.access_token = model.accessToken;
      }

      const response = await authedFetch(
        API_ENDPOINTS.model.customModelCreate,
        {
          method: "POST",
          headers: getAuthHeaders(),
          body: JSON.stringify(requestBody),
        }
      );

      const result = await response.json();

      if (response.status !== 200) {
        throw new ModelError(
          result.detail ||
            result.message ||
            translate("ui.localization.addModelFailed"),
          response.status
        );
      }
      return result;
    } catch (error) {
      if (error instanceof ModelError) throw error;
      throw new ModelError(translate("ui.localization.addModelFailed"), 500);
    }
  },

  // Finalize default-model auto-configuration after a batch import: empty
  // slots get the best model among the given display names; occupied slots
  // (user- or system-configured) are never touched.
  backfillDefaults: async (displayNames: string[]): Promise<any> => {
    try {
      const response = await authedFetch(
        API_ENDPOINTS.model.customModelBackfillDefaults,
        {
          method: "POST",
          headers: getAuthHeaders(),
          body: JSON.stringify({ display_names: displayNames }),
        }
      );
      const result = await response.json();
      if (response.status !== 200) {
        throw new ModelError(
          result.detail || result.message || "Failed to backfill defaults",
          response.status
        );
      }
      return result;
    } catch (error) {
      if (error instanceof ModelError) throw error;
      throw new ModelError("Failed to backfill defaults", 500);
    }
  },

  addProviderModel: async (model: {
    provider: string;
    type?: ModelType; // v2.6.0: optional — when omitted, backend returns all types and infers per-model
    apiKey: string;
    baseUrl?: string;
    sslVerify?: boolean;
    timeoutSeconds?: number;
    httpHeaders?: Record<string, string>;
  }): Promise<any[]> => {
    try {
      const response = await authedFetch(
        API_ENDPOINTS.model.customModelCreateProvider,
        {
          method: "POST",
          headers: getAuthHeaders(),
          body: JSON.stringify({
            provider: model.provider,
            ...(model.type !== undefined ? { model_type: model.type } : {}),
            api_key: model.apiKey,
            ssl_verify: model.sslVerify ?? true,
            timeout_seconds: model.timeoutSeconds ?? 120,
            http_headers: model.httpHeaders ?? {},
            ...(model.baseUrl ? { base_url: model.baseUrl } : {}),
          }),
        }
      );

      const result = await response.json();

      if (response.status !== 200) {
        throw new ModelError(
          result.detail ||
            result.message ||
            translate("ui.localization.addModelFailed"),
          response.status
        );
      }
      return result.data || [];
    } catch (error) {
      if (error instanceof ModelError) throw error;
      throw new ModelError(translate("ui.localization.addModelFailed"), 500);
    }
  },

  addBatchCustomModel: async (model: {
    api_key: string;
    provider: string;
    type?: ModelType; // v2.6.0: optional — per-model type is carried in each model entry
    models: any[];
  }): Promise<number> => {
    try {
      const response = await authedFetch(
        API_ENDPOINTS.model.customModelBatchCreate,
        {
          method: "POST",
          headers: getAuthHeaders(),
          body: JSON.stringify({
            api_key: model.api_key,
            models: model.models,
            ...(model.type !== undefined ? { type: model.type } : {}),
            provider: model.provider,
          }),
        }
      );
      const result = await response.json();

      if (response.status !== 200) {
        throw new ModelError(
          result.detail ||
            result.message ||
            translate("ui.localization.addModelFailed"),
          response.status
        );
      }
      return response.status;
    } catch (error) {
      if (error instanceof ModelError) throw error;
      throw new ModelError(translate("ui.localization.addModelFailed"), 500);
    }
  },

  getProviderSelectedModalList: async (model: {
    provider: string;
    type?: ModelType; // v2.6.0: optional — when omitted, returns all types
    api_key: string;
    baseUrl?: string;
  }): Promise<any[]> => {
    try {
      const response = await authedFetch(
        API_ENDPOINTS.model.getProviderSelectedModalList,
        {
          method: "POST",
          headers: getAuthHeaders(),
          body: JSON.stringify({
            provider: model.provider,
            ...(model.type !== undefined ? { model_type: model.type } : {}),
            api_key: model.api_key,
            ...(model.baseUrl ? { base_url: model.baseUrl } : {}),
          }),
        }
      );
      log.log("getProviderSelectedModalList response", response);
      const result = await response.json();
      log.log("getProviderSelectedModalList result", result);
      if (response.status !== 200) {
        throw new ModelError(
          result.detail ||
            result.message ||
            translate("ui.localization.modelListFailed"),
          response.status
        );
      }
      return result.data || [];
    } catch (error) {
      log.log("getProviderSelectedModalList error", error);
      if (error instanceof ModelError) throw error;
      throw new ModelError(translate("ui.localization.modelListFailed"), 500);
    }
  },

  // List provider models for a specific tenant (admin/manage operation)
  getManageProviderModelList: async (params: {
    tenantId: string;
    provider: string;
    modelType: string;
    apiKey?: string;
    baseUrl?: string;
  }): Promise<any[]> => {
    try {
      const response = await authedFetch(
        API_ENDPOINTS.model.manageProviderModelList,
        {
          method: "POST",
          headers: {
            ...getAuthHeaders(),
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            tenant_id: params.tenantId,
            provider: params.provider,
            model_type: params.modelType,
            ...(params.apiKey ? { api_key: params.apiKey } : {}),
            ...(params.baseUrl ? { base_url: params.baseUrl } : {}),
          }),
        }
      );
      log.log("getManageProviderModelList response", response);
      const result = await response.json();
      log.log("getManageProviderModelList result", result);
      if (response.status !== 200) {
        throw new ModelError(
          result.detail ||
            result.message ||
            "Failed to get provider model list",
          response.status
        );
      }
      return result.data || [];
    } catch (error) {
      log.log("getManageProviderModelList error", error);
      if (error instanceof ModelError) throw error;
      throw new ModelError("Failed to get provider model list", 500);
    }
  },

  updateSingleModel: async (model: {
    grant?: GrantPayload;
    currentDisplayName: string;
    name?: string;
    displayName?: string;
    url: string;
    apiKey?: string;
    maxTokens?: number;
    source?: ModelSource;
    expectedChunkSize?: number;
    maximumChunkSize?: number;
    chunkingBatchSize?: number;
    // TTS specific fields
    modelFactory?: string;
    modelAppid?: string;
    accessToken?: string;
    timeoutSeconds?: number;
    concurrencyLimit?: number;
    contextWindowTokens?: number;
    maxInputTokens?: number;
    maxOutputTokens?: number;
    defaultOutputReserveTokens?: number;
    tokenizerFamily?: string;
    capacitySource?: string;
    acceptedSuggestionMatchKind?: string;
    acceptedCapabilityProfileVersion?: string;
    // v2.6.0 inference params
    temperature?: number | null;
    topP?: number | null;
    extraParams?: Record<string, unknown>;
    // Type change: sent only when the operator re-typed the model. The
    // backend single-update path writes model_type through to the record.
    type?: ModelType;
    // Sent together with a type change: the stored probe status was measured
    // under the old type, so it must not stay "available".
    connectStatus?: ModelConnectStatus;
  }): Promise<void> => {
    try {
      const response = await authedFetch(
        API_ENDPOINTS.model.updateSingleModel(model.currentDisplayName),
        {
          method: "POST",
          headers: getAuthHeaders(),
          body: JSON.stringify({
            grant: model.grant,
            ...(model.displayName !== undefined
              ? { display_name: model.displayName }
              : {}),
            ...(model.name !== undefined ? { model_name: model.name } : {}),
            ...(model.type !== undefined ? { model_type: model.type } : {}),
            ...(model.connectStatus !== undefined
              ? { connect_status: model.connectStatus }
              : {}),
            base_url: model.url,
            ...(model.apiKey?.trim() ? { api_key: model.apiKey } : {}),
            ...(model.maxTokens !== undefined
              ? { max_tokens: model.maxTokens }
              : {}),
            model_factory: model.source || "OpenAI-API-Compatible",
            ...(model.expectedChunkSize !== undefined
              ? { expected_chunk_size: model.expectedChunkSize }
              : {}),
            ...(model.maximumChunkSize !== undefined
              ? { maximum_chunk_size: model.maximumChunkSize }
              : {}),
            ...(model.chunkingBatchSize !== undefined
              ? { chunk_batch: model.chunkingBatchSize }
              : {}),
            ...(model.modelFactory !== undefined
              ? { model_factory: model.modelFactory }
              : {}),
            ...(model.modelAppid !== undefined
              ? { model_appid: model.modelAppid }
              : {}),
            ...(model.accessToken !== undefined
              ? { access_token: model.accessToken }
              : {}),
            ...(model.timeoutSeconds !== undefined
              ? { timeout_seconds: model.timeoutSeconds }
              : {}),
            ...(model.concurrencyLimit !== undefined
              ? { concurrency_limit: model.concurrencyLimit }
              : {}),
            ...buildCapacityRequestBody(model),
            ...buildInferenceParamsRequestBody(model),
          }),
        }
      );
      const result = await response.json();
      if (response.status !== 200) {
        throw new ModelError(
          result.detail ||
            result.message ||
            "Failed to update the custom model",
          response.status
        );
      }
    } catch (error) {
      if (error instanceof ModelError) throw error;
      throw new ModelError("Failed to update the custom model", 500);
    }
  },

  updateBatchModel: async (
    models: {
      model_id: string;
      apiKey?: string;
      maxTokens?: number;
      timeoutSeconds?: number;
      concurrencyLimit?: number;
      contextWindowTokens?: number;
      maxInputTokens?: number;
      maxOutputTokens?: number;
      defaultOutputReserveTokens?: number;
      tokenizerFamily?: string;
      capacitySource?: string;
      // v2.6.0 inference params
      temperature?: number | null;
      topP?: number | null;
      extraParams?: Record<string, unknown>;
    }[],
    provider?: string
  ): Promise<any> => {
    try {
      const response = await authedFetch(API_ENDPOINTS.model.updateBatchModel, {
        method: "POST",
        headers: getAuthHeaders(),
        body: JSON.stringify(
          models.map((m) => ({
            model_id: m.model_id,
            ...(m.apiKey?.trim() ? { api_key: m.apiKey } : {}),
            ...(m.maxTokens !== undefined ? { max_tokens: m.maxTokens } : {}),
            ...(m.timeoutSeconds !== undefined
              ? { timeout_seconds: m.timeoutSeconds }
              : {}),
            ...(m.concurrencyLimit !== undefined
              ? { concurrency_limit: m.concurrencyLimit }
              : {}),
            ...(m.contextWindowTokens !== undefined
              ? { context_window_tokens: m.contextWindowTokens }
              : {}),
            ...(m.maxInputTokens !== undefined
              ? { max_input_tokens: m.maxInputTokens }
              : {}),
            ...(m.maxOutputTokens !== undefined
              ? { max_output_tokens: m.maxOutputTokens }
              : {}),
            ...(m.defaultOutputReserveTokens !== undefined
              ? { default_output_reserve_tokens: m.defaultOutputReserveTokens }
              : {}),
            ...(m.tokenizerFamily !== undefined
              ? { tokenizer_family: m.tokenizerFamily }
              : {}),
            ...(m.capacitySource !== undefined
              ? { capacity_source: m.capacitySource }
              : {}),
            ...(m.temperature !== undefined
              ? { temperature: m.temperature }
              : {}),
            ...(m.topP !== undefined ? { top_p: m.topP } : {}),
            ...(m.extraParams !== undefined
              ? { extra_params: m.extraParams }
              : {}),
            ...(provider ? { model_factory: provider } : {}),
          }))
        ),
      });
      const result = await response.json();
      if (response.status !== 200) {
        throw new ModelError(
          result.detail ||
            result.message ||
            "Failed to update the custom model",
          response.status
        );
      }
      return result;
    } catch (error) {
      if (error instanceof ModelError) throw error;
      throw new ModelError("Failed to update the custom model", 500);
    }
  },

  // Delete custom model
  deleteCustomModel: async (
    displayName: string,
    provider?: string
  ): Promise<void> => {
    try {
      const baseUrl = API_ENDPOINTS.model.customModelDelete(displayName);
      const url = provider
        ? `${baseUrl}&provider=${encodeURIComponent(provider)}`
        : baseUrl;
      const response = await authedFetch(url, {
        method: "POST",
        headers: getAuthHeaders(),
      });
      const result = await response.json();
      if (response.status !== 200) {
        throw new ModelError(
          result.detail ||
            result.message ||
            translate("ui.localization.deleteModelFailed"),
          response.status
        );
      }
    } catch (error) {
      if (error instanceof ModelError) throw error;
      throw new ModelError(translate("ui.localization.deleteModelFailed"), 500);
    }
  },

  // Verify custom model connection
  verifyCustomModel: async (
    displayName: string,
    modelType: string,
    signal?: AbortSignal
  ): Promise<boolean> => {
    return runModelCheck(async () => {
      try {
        if (!displayName) return false;
        const response = await authedFetch(
          API_ENDPOINTS.model.customModelHealthcheck(displayName, modelType),
          {
            method: "POST",
            headers: getAuthHeaders(),
            signal,
          }
        );
        const result = await response.json();
        if (response.status === 200 && result.data) {
          return result.data.connectivity;
        }
        return false;
      } catch (error) {
        if (error instanceof Error && error.name === "AbortError") {
          log.warn(`验证模型 ${displayName} 连接被取消`);
          throw error;
        }
        log.error(`验证模型 ${displayName} 连接失败:`, error);
        return false;
      }
    }, signal);
  },

  checkManageTenantModelConnectivityDetail: async (
    tenantId: string,
    displayName: string,
    modelType: string,
    signal?: AbortSignal
  ): Promise<ModelConnectivityResult> => {
    return runModelCheck(async () => {
      try {
        if (!displayName) return { connectivity: false };
        const response = await authedFetch(
          API_ENDPOINTS.model.manageModelHealthcheck,
          {
            method: "POST",
            headers: {
              ...getAuthHeaders(),
              "Content-Type": "application/json",
            },
            body: JSON.stringify({
              tenant_id: tenantId,
              display_name: displayName,
              model_type: modelType,
            }),
            signal,
          }
        );
        const result = await response.json();
        if (response.status === 200 && result.data) {
          return {
            connectivity: Boolean(result.data.connectivity),
            modelName: result.data.model_name,
            error: result.data.error,
          };
        }
        return {
          connectivity: false,
          error: result.detail || result.message,
        };
      } catch (error) {
        if (error instanceof Error && error.name === "AbortError") {
          throw error;
        }
        return {
          connectivity: false,
          error: error instanceof Error ? error.message : String(error),
        };
      }
    }, signal);
  },

  // Check model connectivity for a specific tenant (admin/manage operation)
  checkManageTenantModelConnectivity: async (
    tenantId: string,
    displayName: string,
    modelType: string,
    signal?: AbortSignal
  ): Promise<boolean> => {
    return runModelCheck(async () => {
      try {
        if (!displayName) return false;
        const response = await authedFetch(
          API_ENDPOINTS.model.manageModelHealthcheck,
          {
            method: "POST",
            headers: {
              ...getAuthHeaders(),
              "Content-Type": "application/json",
            },
            body: JSON.stringify({
              tenant_id: tenantId,
              display_name: displayName,
              model_type: modelType,
            }),
            signal,
          }
        );
        const result = await response.json();
        if (response.status === 200 && result.data) {
          return result.data.connectivity;
        }
        return false;
      } catch (error) {
        if (error instanceof Error && error.name === "AbortError") {
          log.warn(`验证模型 ${displayName} (租户: ${tenantId}) 连接被取消`);
          throw error;
        }
        log.error(`验证模型 ${displayName} (租户: ${tenantId}) 连接失败:`, error);
        return false;
      }
    }, signal);
  },

  // Verify model configuration connectivity before adding it
  verifyModelConfigConnectivity: async (
    config: {
      modelName?: string;
      modelType: ModelType;
      baseUrl?: string;
      apiKey?: string;
      maxTokens?: number;
      embeddingDim?: number;
      // STT specific fields
      modelFactory?: string;
      modelAppid?: string;
      accessToken?: string;
      // v2.6.0 inference params (passed through; do not affect connectivity)
      temperature?: number | null;
      topP?: number | null;
      extraParams?: Record<string, unknown>;
      // Edit-dialog probes: when set, the backend falls back to the stored
      // api_key for this model when apiKey is empty/placeholder.
      modelId?: number;
    },
    signal?: AbortSignal
  ): Promise<ModelValidationResponse> => {
    return runModelCheck(async () => {
      try {
        const requestBody: any = {
          model_name: config.modelName || "",
          model_type: config.modelType,
          api_key: config.apiKey || "sk-no-api-key",
          base_url: config.baseUrl || "",
          ...(config.modelId !== undefined
            ? { probe_model_id: config.modelId }
            : {}),
          ...(config.maxTokens !== undefined
            ? { max_tokens: config.maxTokens }
            : {}),
          embedding_dim: config.embeddingDim || 1024,
          ...buildInferenceParamsRequestBody(config),
        };

        // Add STT specific fields if provided
        if (config.modelFactory) {
          requestBody.model_factory = config.modelFactory;
        }
        if (config.modelAppid) {
          requestBody.model_appid = config.modelAppid;
        }
        if (config.accessToken) {
          requestBody.access_token = config.accessToken;
        }

        const response = await authedFetch(
          API_ENDPOINTS.model.verifyModelConfig,
          {
            method: "POST",
            headers: getAuthHeaders(),
            body: JSON.stringify(requestBody),
            signal,
          }
        );

        const result = await response.json();

        if (response.status === 200 && result.data) {
          return {
            connectivity: result.data.connectivity,
            model_name: result.data.model_name || "UNKNOWN_MODEL",
            error: result.data.connectivity
              ? undefined
              : result.data.error || result.detail || result.message,
            capacitySuggestion: mapCapacitySuggestionFromApi(
              result.data.capacity_suggestion
            ),
          };
        }

        return {
          connectivity: false,
          model_name: result.data?.model_name || "UNKNOWN_MODEL",
          error:
            result.detail || result.message || "Connection verification failed",
          capacitySuggestion: null,
        };
      } catch (error) {
        if (error instanceof Error && error.name === "AbortError") {
          log.warn("Model configuration connectivity verification cancelled");
          throw error;
        }
        log.error("Model configuration connectivity verification failed:", error);
        return {
          connectivity: false,
          model_name: "UNKNOWN_MODEL",
          error: error instanceof Error ? error.message : String(error),
          capacitySuggestion: null,
        };
      }
    }, signal);
  },

  suggestCapacity: async (params: {
    modelName: string;
    baseUrl?: string;
    providerHint?: string;
    apiKey?: string;
    modelType?: ModelType;
  }): Promise<CapacitySuggestion> => {
    try {
      const response = await authedFetch(API_ENDPOINTS.model.suggestCapacity, {
        method: "POST",
        headers: getAuthHeaders(),
        body: JSON.stringify({
          model_name: params.modelName,
          ...(params.baseUrl ? { base_url: params.baseUrl } : {}),
          ...(params.providerHint
            ? { provider_hint: params.providerHint }
            : {}),
          ...(params.apiKey ? { api_key: params.apiKey } : {}),
          ...(params.modelType ? { model_type: params.modelType } : {}),
        }),
      });

      const result = await response.json();
      if (response.status !== STATUS_CODES.SUCCESS || !result.data) {
        throw new ModelError(
          result.detail || result.message || "Failed to suggest model capacity",
          response.status
        );
      }
      const mapped = mapCapacitySuggestionFromApi(result.data);
      if (!mapped) {
        throw new ModelError(
          "Failed to suggest model capacity",
          response.status
        );
      }
      return mapped;
    } catch (error) {
      if (error instanceof ModelError) throw error;
      log.warn("Failed to suggest model capacity:", error);
      throw new ModelError("Failed to suggest model capacity", 500);
    }
  },

  getCapacityCoverage: async (): Promise<CapacityCoverage> => {
    try {
      const response = await authedFetch(API_ENDPOINTS.model.capacityCoverage, {
        headers: getAuthHeaders(),
      });
      const result = await response.json();
      if (response.status !== STATUS_CODES.SUCCESS || !result.data) {
        return { totalLlmVlm: 0, bareCount: 0, bareModels: [] };
      }
      return mapCapacityCoverageFromApi(result.data);
    } catch (error) {
      log.warn("Failed to load model capacity coverage:", error);
      return { totalLlmVlm: 0, bareCount: 0, bareModels: [] };
    }
  },

  // Get LLM model list for generation
  getLLMModels: async (): Promise<ModelOption[]> => {
    try {
      const response = await authedFetch(API_ENDPOINTS.model.llmModelList, {
        headers: getAuthHeaders(),
      });
      const result = await response.json();

      if (response.status === STATUS_CODES.SUCCESS && result.data) {
        // Return all models, not just available ones
        return result.data.map((model: any) => ({
          id: model.model_id || model.id,
          name: model.model_name || model.name,
          type: MODEL_TYPES.LLM,
          maxTokens: model.max_tokens || 0,
          source: model.model_factory || MODEL_SOURCES.OPENAI_API_COMPATIBLE,
          apiKey: "",
          hasApiKey:
            model.has_api_key ?? model.has_credential ?? Boolean(model.api_key),
          hasAccessToken: model.has_access_token ?? Boolean(model.access_token),
          apiUrl: model.base_url || "",
          displayName: model.display_name || model.model_name || model.name,
          connect_status: model.connect_status as ModelConnectStatus,
          ...mapOutletStateFromApi(model),
          ...mapInferenceParamsFromApi(model),
          reasoningCapability: model.reasoning_capability ?? undefined,
        }));
      }

      return [];
    } catch (error) {
      log.warn("Failed to load LLM models:", error);
      return [];
    }
  },

  // Manage tenant models (for admin operations with tenant_id)
  getManageTenantModels: async (params: {
    tenantId: string;
    modelType?: string;
    page?: number;
    pageSize?: number;
  }): Promise<{
    models: ModelOption[];
    total: number;
    page: number;
    pageSize: number;
    totalPages: number;
    tenantName: string;
  }> => {
    try {
      const response = await authedFetch(API_ENDPOINTS.model.manageModelList, {
        method: "POST",
        headers: {
          ...getAuthHeaders(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          tenant_id: params.tenantId,
          model_type: params.modelType,
          page: params.page || 1,
          page_size: params.pageSize || 20,
        }),
      });
      const result = await response.json();

      if (response.status === STATUS_CODES.SUCCESS && result.data) {
        return {
          models: result.data.models.map((model: any) => ({
            id: model.model_id,
            name: model.model_name,
            type: model.model_type as ModelType,
            maxTokens: model.max_tokens || 0,
            source: model.model_factory as ModelSource,
            apiKey: "",
            hasApiKey:
              model.has_api_key ??
              model.has_credential ??
              Boolean(model.api_key),
            hasAccessToken:
              model.has_access_token ?? Boolean(model.access_token),
            apiUrl: model.base_url || "",
            displayName: model.display_name || model.model_name,
            grantScope: model.grant_scope,
            grantGroupNames: model.grant_group_names,
            connect_status: model.connect_status as ModelConnectStatus,
            expectedChunkSize: model.expected_chunk_size,
            maximumChunkSize: model.maximum_chunk_size,
            chunkingBatchSize: model.chunk_batch,
            ...mapCapacityFieldsFromApi(model),
            // v2.6.0 inference params (model-level defaults)
            ...mapInferenceParamsFromApi(model),
            reasoningCapability: model.reasoning_capability ?? undefined,
            // STT specific fields
            modelAppid: model.model_appid,
            accessToken: "",
            timeoutSeconds: model.timeout_seconds,
            concurrencyLimit: model.concurrency_limit,
          })),
          total: result.data.total || 0,
          page: result.data.page || 1,
          pageSize: result.data.page_size || 20,
          totalPages: result.data.total_pages || 0,
          tenantName: result.data.tenant_name || "",
        };
      }

      return {
        models: [],
        total: 0,
        page: 1,
        pageSize: 20,
        totalPages: 0,
        tenantName: "",
      };
    } catch (error) {
      log.warn("Failed to load manage tenant models:", error);
      return {
        models: [],
        total: 0,
        page: 1,
        pageSize: 20,
        totalPages: 0,
        tenantName: "",
      };
    }
  },

  // Create model for a specific tenant
  createManageTenantModel: async (params: {
    grant?: GrantPayload;
    tenantId: string;
    name: string;
    type: ModelType;
    url: string;
    apiKey: string;
    maxTokens?: number;
    displayName?: string;
    expectedChunkSize?: number;
    maximumChunkSize?: number;
    chunkingBatchSize?: number;
    // STT specific fields
    modelFactory?: string;
    modelAppid?: string;
    accessToken?: string;
    timeoutSeconds?: number;
    concurrencyLimit?: number;
    contextWindowTokens?: number;
    maxInputTokens?: number;
    maxOutputTokens?: number;
    defaultOutputReserveTokens?: number;
    tokenizerFamily?: string;
    capacitySource?: string;
    acceptedSuggestionMatchKind?: string;
    acceptedCapabilityProfileVersion?: string;
    // Connectivity status verified by the add-dialog probe (same purpose as
    // addCustomModel.connectStatus).
    connectStatus?: ModelConnectStatus;
    // v2.6.0 inference params
    temperature?: number | null;
    topP?: number | null;
    extraParams?: Record<string, unknown>;
  }): Promise<any> => {
    try {
      const requestBody: any = {
        grant: params.grant,
        tenant_id: params.tenantId,
        model_repo: "",
        model_name: params.name,
        model_type: params.type,
        base_url: params.url,
        api_key: params.apiKey,
        ...(params.maxTokens !== undefined
          ? { max_tokens: params.maxTokens }
          : {}),
        display_name: params.displayName || params.name,
        model_factory: params.modelFactory || "OpenAI-API-Compatible",
        connect_status: params.connectStatus,
        expected_chunk_size: params.expectedChunkSize,
        maximum_chunk_size: params.maximumChunkSize,
        chunk_batch: params.chunkingBatchSize,
        timeout_seconds: params.timeoutSeconds,
        concurrency_limit: params.concurrencyLimit,
        ...buildCapacityRequestBody(params),
        ...buildInferenceParamsRequestBody(params),
      };

      // Add STT specific fields
      if (params.modelFactory) {
        requestBody.model_factory = params.modelFactory;
      }
      if (params.modelAppid) {
        requestBody.model_appid = params.modelAppid;
      }
      if (params.accessToken) {
        requestBody.access_token = params.accessToken;
      }

      const response = await authedFetch(
        API_ENDPOINTS.model.manageModelCreate,
        {
          method: "POST",
          headers: {
            ...getAuthHeaders(),
            "Content-Type": "application/json",
          },
          body: JSON.stringify(requestBody),
        }
      );

      const result = await response.json();
      if (response.status !== STATUS_CODES.SUCCESS) {
        throw new ModelError(
          result.detail ||
            result.message ||
            "Failed to create model for tenant",
          response.status
        );
      }
      return result;
    } catch (error) {
      if (error instanceof ModelError) throw error;
      log.warn("Failed to create manage tenant model:", error);
      throw new ModelError("Failed to create model for tenant", 500);
    }
  },

  // Update model for a specific tenant
  updateManageTenantModel: async (params: {
    grant?: GrantPayload;
    tenantId: string;
    currentDisplayName: string;
    name?: string;
    displayName?: string;
    url?: string;
    apiKey?: string;
    maxTokens?: number;
    expectedChunkSize?: number;
    maximumChunkSize?: number;
    chunkingBatchSize?: number;
    // TTS specific fields
    modelFactory?: string;
    modelAppid?: string;
    accessToken?: string;
    timeoutSeconds?: number;
    concurrencyLimit?: number;
    contextWindowTokens?: number;
    maxInputTokens?: number;
    maxOutputTokens?: number;
    defaultOutputReserveTokens?: number;
    tokenizerFamily?: string;
    capacitySource?: string;
    acceptedSuggestionMatchKind?: string;
    acceptedCapabilityProfileVersion?: string;
    // v2.6.0 inference params
    temperature?: number | null;
    topP?: number | null;
    extraParams?: Record<string, unknown>;
    // Type change: sent only when the operator re-typed the model. The
    // backend manage/update request carries model_type through to the
    // record (multi_embedding pairs deliberately keep their type).
    type?: ModelType;
  }): Promise<void> => {
    try {
      const response = await authedFetch(
        API_ENDPOINTS.model.manageModelUpdate(params.currentDisplayName),
        {
          method: "POST",
          headers: {
            ...getAuthHeaders(),
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            grant: params.grant,
            tenant_id: params.tenantId,
            current_display_name: params.currentDisplayName,
            ...(params.name !== undefined ? { model_name: params.name } : {}),
            ...(params.displayName !== undefined
              ? { display_name: params.displayName }
              : {}),
            ...(params.type !== undefined ? { model_type: params.type } : {}),
            base_url: params.url,
            ...(params.apiKey?.trim() ? { api_key: params.apiKey } : {}),
            ...(params.maxTokens !== undefined
              ? { max_tokens: params.maxTokens }
              : {}),
            ...(params.expectedChunkSize !== undefined
              ? { expected_chunk_size: params.expectedChunkSize }
              : {}),
            ...(params.maximumChunkSize !== undefined
              ? { maximum_chunk_size: params.maximumChunkSize }
              : {}),
            ...(params.chunkingBatchSize !== undefined
              ? { chunk_batch: params.chunkingBatchSize }
              : {}),
            ...(params.modelFactory !== undefined
              ? { model_factory: params.modelFactory }
              : {}),
            ...(params.modelAppid !== undefined
              ? { model_appid: params.modelAppid }
              : {}),
            ...(params.accessToken !== undefined
              ? { access_token: params.accessToken }
              : {}),
            ...(params.timeoutSeconds !== undefined
              ? { timeout_seconds: params.timeoutSeconds }
              : {}),
            ...(params.concurrencyLimit !== undefined
              ? { concurrency_limit: params.concurrencyLimit }
              : {}),
            ...buildCapacityRequestBody(params),
            ...buildInferenceParamsRequestBody(params),
          }),
        }
      );

      const result = await response.json();
      if (response.status !== STATUS_CODES.SUCCESS) {
        throw new ModelError(
          result.detail ||
            result.message ||
            "Failed to update model for tenant",
          response.status
        );
      }
    } catch (error) {
      if (error instanceof ModelError) throw error;
      log.warn("Failed to update manage tenant model:", error);
      throw new ModelError("Failed to update model for tenant", 500);
    }
  },

  // Delete model from a specific tenant
  deleteManageTenantModel: async (params: {
    tenantId: string;
    displayName: string;
  }): Promise<void> => {
    try {
      const response = await authedFetch(
        API_ENDPOINTS.model.manageModelDelete(params.displayName),
        {
          method: "POST",
          headers: {
            ...getAuthHeaders(),
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            tenant_id: params.tenantId,
            display_name: params.displayName,
          }),
        }
      );

      const result = await response.json();
      if (response.status !== STATUS_CODES.SUCCESS) {
        throw new ModelError(
          result.detail ||
            result.message ||
            "Failed to delete model for tenant",
          response.status
        );
      }
    } catch (error) {
      if (error instanceof ModelError) throw error;
      log.warn("Failed to delete manage tenant model:", error);
      throw new ModelError("Failed to delete model for tenant", 500);
    }
  },

  // Batch create models for a specific tenant
  batchCreateManageTenantModels: async (params: {
    tenantId: string;
    provider: string;
    type?: string; // v2.6.0: optional — per-model type is carried in each model entry
    apiKey: string;
    models: Array<{
      id: string;
      object?: string;
      created?: number;
      owned_by?: string;
      max_tokens?: number;
      model_type?: string;
      model_name?: string;
      display_name?: string;
      [key: string]: unknown;
    }>;
  }): Promise<{
    tenantId: string;
    provider: string;
    type: string;
    modelsCount: number;
  }> => {
    try {
      const response = await authedFetch(
        API_ENDPOINTS.model.manageModelBatchCreate,
        {
          method: "POST",
          headers: {
            ...getAuthHeaders(),
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            tenant_id: params.tenantId,
            provider: params.provider,
            ...(params.type !== undefined ? { type: params.type } : {}),
            api_key: params.apiKey,
            models: params.models,
          }),
        }
      );

      const result = await response.json();
      if (response.status !== STATUS_CODES.SUCCESS) {
        throw new ModelError(
          result.detail ||
            result.message ||
            "Failed to batch create models for tenant",
          response.status
        );
      }
      return {
        tenantId: result.data.tenant_id,
        provider: result.data.provider,
        type: result.data.type,
        modelsCount: result.data.models_count,
      };
    } catch (error) {
      if (error instanceof ModelError) throw error;
      log.warn("Failed to batch create manage tenant models:", error);
      throw new ModelError("Failed to batch create models for tenant", 500);
    }
  },

  // Create/fetch provider models for a specific tenant (admin/manage operation)
  addManageProviderModel: async (params: {
    tenantId: string;
    provider: string;
    type?: ModelType; // v2.6.0: optional — when omitted, returns all types
    apiKey: string;
    baseUrl?: string;
    sslVerify?: boolean;
    timeoutSeconds?: number;
    httpHeaders?: Record<string, string>;
  }): Promise<any[]> => {
    try {
      const response = await authedFetch(
        API_ENDPOINTS.model.manageProviderModelCreate,
        {
          method: "POST",
          headers: {
            ...getAuthHeaders(),
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            tenant_id: params.tenantId,
            provider: params.provider,
            ...(params.type !== undefined ? { model_type: params.type } : {}),
            api_key: params.apiKey,
            ssl_verify: params.sslVerify ?? true,
            timeout_seconds: params.timeoutSeconds ?? 120,
            http_headers: params.httpHeaders ?? {},
            ...(params.baseUrl ? { base_url: params.baseUrl } : {}),
          }),
        }
      );

      const result = await response.json();
      if (response.status !== STATUS_CODES.SUCCESS) {
        throw new ModelError(
          result.detail ||
            result.message ||
            "Failed to create provider models for tenant",
          response.status
        );
      }
      return result.data || [];
    } catch (error) {
      if (error instanceof ModelError) throw error;
      log.warn("Failed to create manage provider models:", error);
      throw new ModelError("Failed to create provider models for tenant", 500);
    }
  },

  // Get provider selected modal list for a specific tenant (admin/manage operation)
  getManageProviderSelectedModalList: async (params: {
    tenantId: string;
    provider: string;
    type?: ModelType; // v2.6.0: optional — when omitted, returns all types
  }): Promise<any[]> => {
    try {
      const response = await authedFetch(
        API_ENDPOINTS.model.manageProviderModelList,
        {
          method: "POST",
          headers: {
            ...getAuthHeaders(),
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            tenant_id: params.tenantId,
            provider: params.provider,
            ...(params.type !== undefined ? { model_type: params.type } : {}),
          }),
        }
      );

      const result = await response.json();
      if (response.status !== STATUS_CODES.SUCCESS) {
        throw new ModelError(
          result.detail ||
            result.message ||
            "Failed to get provider selected list for tenant",
          response.status
        );
      }
      return result.data || [];
    } catch (error) {
      if (error instanceof ModelError) throw error;
      log.warn("Failed to get manage provider selected list:", error);
      throw new ModelError(
        "Failed to get provider selected list for tenant",
        500
      );
    }
  },

  // ================================================================
  // Preset Model Catalog (预置模型目录) - readonly queries.
  // Single-call fetch is preferred: getFullCatalog() returns every
  // provider + model in one payload.  All filtering / profile lookups
  // happen client-side, reducing network round-trips on the Add-Model
  // page.  The older 3-endpoint methods are preserved for backwards
  // compatibility but are no longer used internally.
  // ================================================================

  async getFullCatalog(): Promise<{
    catalog: ModelCatalogFullPayload;
    catalogAvailable: boolean;
  }> {
    try {
      const response = await fetch(API_ENDPOINTS.model.catalogAll, {
        method: "GET",
        headers: { ...getAuthHeaders() },
      });
      const result = await response.json();
      const data = result.data || {
        version: "0.0.0",
        metadata: {},
        providers: [],
      };
      return {
        catalog: data as ModelCatalogFullPayload,
        catalogAvailable: !!result.catalog_available,
      };
    } catch (error) {
      log.warn("Model catalog full query failed:", error);
      return {
        catalog: { version: "0.0.0", metadata: {}, providers: [] },
        catalogAvailable: false,
      };
    }
  },

  /** @deprecated Use getFullCatalog() and filter client-side. */
  async listCatalogProviders(): Promise<{
    providers: ModelCatalogProviderInfo[];
    catalogAvailable: boolean;
  }> {
    try {
      const response = await fetch(API_ENDPOINTS.model.catalogProviders, {
        method: "GET",
        headers: { ...getAuthHeaders() },
      });
      const result = await response.json();
      return {
        providers: (result.data || []) as ModelCatalogProviderInfo[],
        catalogAvailable: !!result.catalog_available,
      };
    } catch (error) {
      log.warn("Model catalog providers query failed:", error);
      return { providers: [], catalogAvailable: false };
    }
  },

  /** @deprecated Use getFullCatalog() and filter client-side. */
  async listCatalogModels(
    provider: string,
    modelType?: ModelType
  ): Promise<{
    models: ModelCatalogModelEntry[];
    catalogAvailable: boolean;
  }> {
    try {
      const url = API_ENDPOINTS.model.catalogProviderModels(
        provider,
        modelType
      );
      const response = await fetch(url, {
        method: "GET",
        headers: { ...getAuthHeaders() },
      });
      const result = await response.json();
      return {
        models: (result.data || []) as ModelCatalogModelEntry[],
        catalogAvailable: !!result.catalog_available,
      };
    } catch (error) {
      log.warn(
        `Model catalog models query failed for provider=${provider}:`,
        error
      );
      return { models: [], catalogAvailable: false };
    }
  },

  /** @deprecated Use getFullCatalog() and look up profile client-side. */
  async getCatalogModelProfile(
    provider: string,
    modelName: string
  ): Promise<{
    profile: ModelCatalogProfile | null;
    catalogAvailable: boolean;
  }> {
    try {
      const url = API_ENDPOINTS.model.catalogModelProfile(provider, modelName);
      const response = await fetch(url, {
        method: "GET",
        headers: { ...getAuthHeaders() },
      });
      if (response.status === 404) {
        return { profile: null, catalogAvailable: true };
      }
      const result = await response.json();
      return {
        profile: (result.data || null) as ModelCatalogProfile | null,
        catalogAvailable: !!result.catalog_available,
      };
    } catch (error) {
      log.warn(
        `Model catalog profile query failed for ${provider}/${modelName}:`,
        error
      );
      return { profile: null, catalogAvailable: false };
    }
  },

  // ================================================================
  // v2.6.0: Fixed inference field specs by model type.
  // Returned by GET /model/catalog/inference_field_specs and used by
  // ModelAdvancedSettings.tsx to dynamically render the per-type
  // advanced settings form. Falls back to an empty object on failure
  // so the caller can render a no-fields form instead of crashing.
  // ================================================================
  async getInferenceFieldSpecs(): Promise<InferenceFieldSpecsByType> {
    try {
      const response = await fetch(
        API_ENDPOINTS.model.catalogInferenceFieldSpecs,
        {
          method: "GET",
          headers: { ...getAuthHeaders() },
        }
      );
      const result = await response.json();
      if (response.status === STATUS_CODES.SUCCESS && result.data) {
        return result.data as InferenceFieldSpecsByType;
      }
      return {};
    } catch (error) {
      log.warn("Failed to load inference field specs:", error);
      return {};
    }
  },
};

// -------- Provider detection helpers (for UI rendering) --------

/**
 * Detect provider key from the given base URL by substring matching using single hint strings.
 */
export function detectProviderFromUrl(
  apiUrl: string | undefined | null
): ModelProviderKey | null {
  if (!apiUrl) return null;
  const lower = apiUrl.toLowerCase();
  for (const key of MODEL_PROVIDER_KEYS) {
    const hint = PROVIDER_HINTS[key];
    if (lower.includes(hint)) return key;
  }
  return null;
}

/**
 * Get provider icon path from a base URL, falling back to default icon when unknown.
 */
export function getProviderIconByUrl(
  apiUrl: string | undefined | null
): string {
  const key = detectProviderFromUrl(apiUrl);
  return key
    ? PROVIDER_ICON_MAP[key] || DEFAULT_PROVIDER_ICON
    : DEFAULT_PROVIDER_ICON;
}

/**
 * Get icon for official ModelEngine items explicitly.
 */
export function getOfficialProviderIcon(): string {
  return OFFICIAL_PROVIDER_ICON;
}
