// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { profileOutputLimit } from "@/lib/modelProfileLimits";
import { ModelGrantSettings } from "@/components/model/ModelGrantSettings";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { grantQueryKeys, toGrantPayload } from "@/services/resourceGrantService";
import type { GrantDraft } from "@/types/resourceGrant";

import { ModelCapacityFields } from "@/components/model/ModelCapacityFields";
import { ModelParameterPanel } from "@/components/model/ModelParameterPanel";

import { ModelOutletForm } from "@/components/model/ModelOutletForm";

import {
  ModelThinkingSettings,
  thinkingDegreeKeys,
  thinkingEnabled,
} from "@/components/model/ModelThinkingSettings";
import {
  parseRequestParameters,
  RequestParametersEditor,
} from "@/components/model/RequestParametersEditor";
import { ModelRequestSettings } from "@/components/model/ModelRequestSettings";
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Form, Input, Modal, Select, Switch, Tooltip } from "antd";
import { useTranslation } from "react-i18next";

import { ShieldCheck } from "lucide-react";
import { ModelCheckSummary } from "@/components/model/ModelCheckSummary";
import { modelCheckFailure } from "@/lib/modelCheckIssues";
import {
  outletSamplingRules,
  outletSamplingValues,
  samplingComplete,
} from "@/lib/modelSamplingParameters";
import { ModelParameterField } from "@/components/model/ModelParameterField";
import { ApiError } from "@/services/api";
import {
  createModelOutlet,
  confirmModelOutletMigration,
  updateModelOutlet,
  previewModelOutletPatch,
  listModelProfiles,
  listProviderProfiles,
  previewModelProfile,
  validateModelOutlet,
} from "@/services/modelProfileService";
import type {
  ModelOutletValidationResponse,
  ModelOutletProfile,
  ModelOutletResponse,
  ModelOutletPatchRequest,
  ModelProfileDraftRequest,
  ModelProfileDraftResponse,
  ModelParameterRule,
  ThinkingControlFormat,
  ThinkingDegreeMode,
} from "@/types/modelProfile";

import {
  suggestModelProfile,
  isApproximateProfile,
  matchesProfileKeywords,
} from "./profileSuggestion";

const otherProfileLimits = {
  combined_window: 32768,
  output_limit: 8192,
};

const previewValidationKeys: Record<string, string> = {
  PARAMETER_UNKNOWN: "unknown",
  PARAMETER_VALUE_INVALID: "value",
  PARAMETER_VALUE_REQUIRED: "required",
  FIXED_PARAMETER: "fixed",
  PARAMETER_NOT_EDITABLE: "fixed",
  PARAMETER_DEPENDENCY: "dependency",
  PARAMETER_LIMIT_EXCEEDED: "outputLimit",
  PARAMETER_UPDATE_CONFLICT: "updateConflict",
  MODEL_PROFILE_CAPABILITY_LOCKED: "toolsLocked",
  THINKING_FORMAT_UNKNOWN: "thinkingFormat",
  THINKING_MODE_UNKNOWN: "thinkingMode",
  MODEL_HTTP_AUTH_CONFLICT: "headerAuthConflict",
  MODEL_HTTP_HEADERS_INVALID: "headers",
  PARAMETER_JSON_INVALID: "parameterJson",
  API_PATH_CONFLICT: "parameterConflict",
  API_PATH_INVALID: "parameterPath",
  EXTRA_API_PARAMETER_INVALID: "parameterEntry",
  EXTRA_API_PARAMETERS_LIMIT: "parameterLimit",
  RESERVED_API_PATH: "parameterReserved",
  PROFILE_SELECTION_REQUIRED: "chooseProfile",
  PROFILE_CONFLICT: "profileConflict",
  MODEL_PROFILE_NOT_FOUND: "profileMissing",
  PROVIDER_PROFILE_NOT_FOUND: "profileMissing",
  MODEL_OUTLET_NOT_FOUND: "outletMissing",
};

function baseUrlIssue(value: string) {
  if (value.length > 500) return "baseUrlLength";
  if (!value) return undefined;
  const authority = /^https?:\/\/([^/?#]+)/i.exec(value)?.[1];
  if (!authority) return "baseUrl";
  try {
    const url = new URL(value);
    if (authority.includes("@")) return "baseUrlCredentials";
    if (url.hash) return "baseUrlFragment";
    return url.hostname ? undefined : "baseUrl";
  } catch {
    return "baseUrl";
  }
}

interface ModelOutletAddFormProps {
  editing?: ModelOutletResponse;
  reviewMigration?: boolean;
  typeControl?: ReactNode;
  configuration?: {
    profileLocked?: boolean;
    draft: ModelProfileDraftRequest;
    onApply: (draft: ModelProfileDraftRequest) => void;
  };
  onDone: () => void;
  onPendingChange: (pending: boolean) => void;
  onSuccess: (model: { name: string; type: "llm" }) => void;
}

export function ModelOutletAddForm({
  editing,
  reviewMigration = false,
  onDone,
  onSuccess,
  onPendingChange,
  configuration,
  typeControl,
}: ModelOutletAddFormProps) {
  const { t } = useTranslation();
  const fieldId = useId();
  const { message } = App.useApp();
  const { user } = useAuthorizationContext();
  const queryClient = useQueryClient();
  const [grant, setGrant] = useState<GrantDraft>();
  useEffect(() => setGrant(undefined), [editing?.model_id]);
  const initial = useMemo<ModelProfileDraftRequest | undefined>(() => {
    if (!editing) return configuration?.draft;
    const p = editing.profile;
    const refs = p.provenance?.atomic_refs;
    const toolsStatus = p.capabilities.tools?.status;
    return {
      selection_mode: "manual",
      model_profile: refs?.model
        ? { key: refs.model.key, revision: "saved" }
        : null,
      provider_profile: refs?.provider
        ? { key: refs.provider.key, revision: "saved" }
        : null,
      provider_info: { ...p.connection, provider_id: p.identity.provider_id },
      request_model_id: p.identity.request_model_id,
      display_name: p.identity.display_name,
      parameter_values: p.parameter_values,
      context_limits: p.capabilities.context,
      context_configuration: p.context_configuration,
      extra_api_parameters: p.extra_api_parameters,
      native_tool_call_supported:
        !refs?.model &&
        !refs?.provider &&
        toolsStatus &&
        toolsStatus !== "unknown"
          ? toolsStatus === "supported"
          : undefined,
      thinking_control:
        p.provenance?.provider_metadata?.operator_thinking?.preset ??
        "profile_default",
      thinking_mode:
        p.provenance?.provider_metadata?.operator_thinking_degree?.mode,
    };
  }, [editing, configuration?.draft]);
  const [selectionChanged, setSelectionChanged] = useState(false);
  const [resetParameters, setResetParameters] = useState(false);
  const [switchingProfile, setSwitchingProfile] = useState(false);
  const [pendingProfile, setPendingProfile] = useState<{ key: string | undefined } | null>(null);
  const [keyEdited, setKeyEdited] = useState(false);
  const [keyVisible, setKeyVisible] = useState(false);
  const [headersEdited, setHeadersEdited] = useState(false);
  const [baseUrl, setBaseUrl] = useState(initial?.provider_info.base_url ?? "");
  const [name, setName] = useState(initial?.request_model_id ?? "");
  const [urlTouched, setUrlTouched] = useState(false);
  const [nameTouched, setNameTouched] = useState(false);
  const [displayName, setDisplayName] = useState(initial?.display_name ?? "");
  const [apiKey, setApiKey] = useState(
    editing?.has_credential ? "********" : ""
  );
  const maskedKey = !!editing?.has_credential && /^\*+$/.test(apiKey);
  const invalidKey = !maskedKey && apiKey.includes("********");
  const [providerKey, setProviderKey] = useState<string>(
    initial?.provider_profile?.key ?? "__custom__"
  );
  const [modelKey, setModelKey] = useState<string | undefined>(
    initial?.model_profile?.key ??
      (initial?.selection_mode === "manual" ? "__other__" : undefined)
  );
  const [nativeTools, setNativeTools] = useState(
    initial?.native_tool_call_supported
  );
  const [advanced, setAdvanced] = useState<string[]>(
    !editing && initial?.selection_mode === "manual" && !initial.model_profile
      ? ["advanced"]
      : []
  );
  const [sslVerify, setSslVerify] = useState(
    initial?.provider_info.ssl_verify ?? true
  );
  const [timeout, setTimeoutValue] = useState(
    initial?.provider_info.timeout_seconds ?? 120
  );
  const [values, setValues] = useState<Record<string, unknown>>(
    initial?.parameter_values ?? {}
  );
  const [thinkingControl, setThinkingControl] = useState<ThinkingControlFormat>(
    initial?.thinking_control ?? "profile_default"
  );
  const [thinkingMode, setThinkingMode] = useState<
    ThinkingDegreeMode | undefined
  >(initial?.thinking_mode);
  const [headers, setHeaders] = useState<Record<string, string | null>>(
    editing
      ? Object.fromEntries(
          (editing.http_header_names ?? []).map((name) => [name, null])
        )
      : (initial?.http_headers ?? {})
  );
  const [headersValid, setHeadersValid] = useState(true);
  const [extrasValid, setExtrasValid] = useState(true);
  const [profileSwitchCount, setProfileSwitchCount] = useState(0);
  const [extras, setExtras] = useState(
    JSON.stringify(initial?.extra_api_parameters ?? [], null, 2)
  );
  const [reserve, setReserve] = useState<number | null>(
    initial?.context_configuration?.output_reserve_tokens ?? null
  );
  const [tokenizer, setTokenizer] = useState(
    initial?.context_configuration?.tokenizer_family ?? ""
  );
  const [limits, setLimits] = useState<
    NonNullable<ModelProfileDraftRequest["context_limits"]>
  >(initial?.context_limits ?? {});
  const editState = JSON.stringify([
    baseUrl,
    name,
    displayName,
    maskedKey ? "__saved_key__" : apiKey,
    providerKey,
    modelKey,
    nativeTools,
    sslVerify,
    timeout,
    values,
    thinkingControl,
    thinkingMode,
    headers,
    extras,
    limits,
    resetParameters,
    selectionChanged,
    headersEdited,
  ]);
  const [initialEditState] = useState(editState);
  const reviewOnly =
    !!editing && reviewMigration && editState === initialEditState;
  const providers = useQuery({
    queryKey: ["provider-profiles"],
    queryFn: ({ signal }) => listProviderProfiles({ page_size: 100 }, signal),
  });
  const models = useQuery({
    queryKey: ["model-profiles"],
    queryFn: ({ signal }) => listModelProfiles({ page_size: 100 }, signal),
  });
  const provider = providers.data?.items.find(
    (item) => item.key === providerKey
  );
  const isOther = modelKey === "__other__";
  const canEditNativeTools =
    providerKey === "__custom__" &&
    isOther &&
    !provider &&
    !configuration?.draft.provider_info.provider_id;
  const model = useMemo(
    () =>
      modelKey
        ? models.data?.items.find((item) => item.key === modelKey)
        : suggestModelProfile(name, models.data?.items ?? []),
    [modelKey, models.data, name]
  );
  const hasModel = !!name.trim() || !!model || isOther;
  useEffect(() => {
    if (!hasModel) setExtrasValid(true);
  }, [hasModel]);
  const parsedExtras = useMemo(
    () => (extrasValid ? parseRequestParameters(extras) : null),
    [extras, extrasValid]
  );

  const draft = useMemo<ModelProfileDraftRequest>(
    () => ({
      selection_mode: isOther ? "manual" : "auto",
      provider_profile: provider
        ? { key: provider.key, revision: provider.revision }
        : null,
      model_profile: model
        ? { key: model.key, revision: model.revision }
        : null,
      native_tool_call_supported: canEditNativeTools
        ? (nativeTools ?? false)
        : undefined,
      provider_info: {
        ...initial?.provider_info,
        base_url: baseUrl.trim(),
        ssl_verify: sslVerify,
        timeout_seconds: timeout,
      },
      request_model_id: name.trim(),
      display_name: displayName.trim() || name.trim(),
      authentication_scheme: configuration
        ? (initial?.authentication_scheme ?? "no_auth_v1")
        : apiKey.trim()
          ? "bearer_token_v1"
          : "no_auth_v1",
      context_limits: isOther
        ? {
            ...limits,
            combined_window:
              limits.combined_window ?? otherProfileLimits.combined_window,
            output_limit: limits.output_limit ?? otherProfileLimits.output_limit,
          }
        : limits,
      context_configuration: {
        output_reserve_tokens: reserve,
        tokenizer_family: tokenizer || null,
      },
      parameter_values: values,
      thinking_control: thinkingControl,
      thinking_mode:
        thinkingMode ?? (editing && resetParameters ? "default" : undefined),
      http_headers: Object.fromEntries(
        Object.entries(headers).filter(
          (entry): entry is [string, string] => entry[1] !== null
        )
      ),
      extra_api_parameters: parsedExtras ?? [],
    }),
    [
      thinkingControl,
      thinkingMode,
      editing,
      resetParameters,
      isOther,
      canEditNativeTools,
      nativeTools,
      provider,
      model,
      baseUrl,
      sslVerify,
      timeout,
      name,
      displayName,
      apiKey,
      configuration,
      initial?.authentication_scheme,
      values,
      limits,
      reserve,
      tokenizer,
      parsedExtras,
      headers,
      initial?.provider_info,
    ]
  );
  const makeEditPatch = (
    request: ModelProfileDraftRequest
  ): ModelOutletPatchRequest => ({
    expected_revision: editing!.config_revision,
    reset_parameters: resetParameters,
    display_name: request.display_name ?? request.request_model_id,
    connection: {
      base_url: request.provider_info.base_url,
      ssl_verify: request.provider_info.ssl_verify,
      timeout_seconds: request.provider_info.timeout_seconds,
      concurrency_limit: request.provider_info.concurrency_limit,
    },
    parameter_values: resetParameters
      ? (request.parameter_values ?? {})
      : outletSamplingValues(request.parameter_values ?? {}),
    delete_parameters: resetParameters
      ? []
      : Object.keys(editing!.profile.parameter_values).filter(
          (key) => !Object.hasOwn(request.parameter_values ?? {}, key)
        ),
    // The hidden input limit is inherited; let the backend bound it to the window.
    context_limits: request.context_limits
      ? Object.fromEntries(
          Object.entries(request.context_limits).filter(
            ([key]) => key !== "input_limit"
          )
        )
      : undefined,
    context_configuration: request.context_configuration,
    thinking_control: request.thinking_control,
    thinking_mode: request.thinking_mode,
    native_tool_call_supported: request.native_tool_call_supported,
    extra_api_parameters: request.extra_api_parameters,
    ...(keyEdited && !maskedKey ? { api_key: apiKey.trim() || null } : {}),
    ...(headersEdited ? { http_headers: headers } : {}),
    ...(selectionChanged
      ? {
          request_model_id: request.request_model_id,
          profile_selection: {
            catalog_revision:
              models.data?.catalog_revision ??
              providers.data?.catalog_revision ??
              "",
            model_profile: request.model_profile ?? null,
            provider_profile: request.provider_profile ?? null,
          },
        }
      : {}),
  });
  const [debounced, setDebounced] = useState(draft);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(draft), 300);
    return () => clearTimeout(timer);
  }, [draft]);
  const [catalogRefresh, setCatalogRefresh] = useState(0);
  const [refreshingCatalog, setRefreshingCatalog] = useState(false);
  const refreshCatalog = async () => {
    if (!modelKey && model) setModelKey(model.key);
    setRefreshingCatalog(true);
    try {
      const results = await Promise.all([
        providers.refetch(),
        models.refetch(),
      ]);
      if (results.every((result) => !result.isError)) {
        setCatalogRefresh((version) => version + 1);
      }
    } finally {
      setRefreshingCatalog(false);
    }
  };
  const previewIdentity = (request: ModelProfileDraftRequest) =>
    JSON.stringify([
      request.selection_mode,
      request.model_profile,
      request.provider_profile,
      request.request_model_id,
      request.provider_info.base_url,
    ]);
  const currentIdentity = previewIdentity(draft);
  const [lastPreview, setLastPreview] = useState<{
    identity: string;
    result: ModelProfileDraftResponse;
  }>();
  const preview = useQuery({
    queryKey: [
      "model-profile-preview",
      editing?.model_id,
      debounced,
      selectionChanged,
      resetParameters,
      catalogRefresh,
    ],
    queryFn: async ({ signal }) => {
      const result = editing
        ? await previewModelOutletPatch(
            editing.model_id,
            makeEditPatch(debounced),
            signal
          )
        : await previewModelProfile(debounced, signal);
      if (!signal.aborted)
        setLastPreview({ identity: previewIdentity(debounced), result });
      return result;
    },
    retry: false,
    enabled:
      !refreshingCatalog &&
      !baseUrlIssue(debounced.provider_info.base_url) &&
      debounced.request_model_id.length <= 100 &&
      (!!editing ||
        !!debounced.request_model_id ||
        !!debounced.model_profile) &&
      parsedExtras !== null,
  });
  const previewCurrent = previewIdentity(debounced) === currentIdentity;
  const fullPreview = previewCurrent ? preview.data : undefined;
  const selectedModelKey =
    modelKey ?? model?.key ?? fullPreview?.selected.model ?? undefined;
  const matchingPreview =
    fullPreview ??
    (lastPreview?.identity === currentIdentity
      ? lastPreview.result
      : undefined);
  const view =
    matchingPreview ??
    (editing && !selectionChanged
      ? {
          field_specs: editing.profile.parameter_rules,
          parameter_values: editing.profile.parameter_values,
          capabilities: editing.profile.capabilities,
        }
      : undefined);
  const toolsCapability = (
    matchingPreview?.capabilities.tools ??
    (editing && !selectionChanged
      ? editing.profile.capabilities.tools
      : undefined) ??
    model?.configuration?.capabilities.tools ??
    provider?.configuration?.capabilities.tools
  ) as ModelOutletProfile["capabilities"]["tools"];
  const nativeToolsEnabled = canEditNativeTools
    ? nativeTools === true
    : toolsCapability?.status === "supported";
  const reasoningSupported =
    (view?.capabilities.reasoning as { status?: string } | undefined)
      ?.status === "supported";
  const outletThinkingEnabled = thinkingEnabled(
    view?.field_specs ?? [],
    { ...view?.parameter_values, ...values },
    reasoningSupported
  );
  const appliedProvider = fullPreview
    ? fullPreview.selected.provider
    : editing && !selectionChanged
      ? initial?.provider_profile?.key
      : draft.provider_profile?.key;
  const settledDraft = JSON.stringify(debounced) === JSON.stringify(draft);
  const previewError =
    settledDraft && parsedExtras !== null ? preview.error : null;
  const apiError = previewError instanceof ApiError ? previewError : undefined;
  const errorCode = apiError ? String(apiError.code) : "";
  const previewUnavailable =
    !apiError || errorCode === "request_failed" || Number(errorCode) >= 500;
  const previewConflict =
    errorCode === "409" || errorCode === "MODEL_OUTLET_VERSION_CONFLICT";
  const errorDetails = apiError?.details;
  const category =
    typeof errorDetails?.category === "string"
      ? errorDetails.category
      : errorCode === "404" && editing ? "MODEL_OUTLET_NOT_FOUND" : errorCode;
  const path = typeof errorDetails?.field === "string" ? errorDetails.field : "";
  const parameterName = path.split("/").filter(Boolean).at(-1) ?? "";
  const thinkingDependency =
    category === "PARAMETER_DEPENDENCY" &&
    thinkingDegreeKeys.includes(parameterName);
  const diagnosticKey = thinkingDependency
    ? "thinkingDependency"
    : Object.hasOwn(previewValidationKeys, category)
      ? previewValidationKeys[category]
      : undefined;
  const previewDiagnostic = diagnosticKey
    ? t(`modelProfile.validation.${diagnosticKey}`, {
        field: t(`modelProfile.parameterLabel.${parameterName}`, {
          defaultValue: parameterName || t("modelProfile.validation.parameter"),
        }),
      })
    : undefined;
  let issueSection: string | undefined;
  if (diagnosticKey) {
    if (["chooseProfile", "profileMissing", "profileConflict"].includes(diagnosticKey)) {
      issueSection = "profile";
    } else if (["headers", "headerAuthConflict"].includes(diagnosticKey) && !configuration) {
      issueSection = "headers";
    } else if (hasModel) {
      if (diagnosticKey.startsWith("parameter")) issueSection = "request";
      else if (
        diagnosticKey === "outputLimit" ||
        ["combined_window", "input_limit", "output_limit", "max_output_tokens"].includes(
          parameterName
        )
      ) {
        issueSection = "capacity";
      } else if (diagnosticKey === "toolsLocked") issueSection = "tools";
      else if (
        thinkingDegreeKeys.includes(parameterName) ||
        ["enable_thinking", "thinking_control", "thinking_mode"].includes(parameterName) ||
        ["thinkingFormat", "thinkingMode"].includes(diagnosticKey)
      ) {
        issueSection = "thinking";
      } else if (
        ["temperature", "top_p", "top_k"].includes(parameterName) ||
        view?.field_specs.some(
          (rule) => rule.key === parameterName && rule.ui_group !== "reasoning"
        )
      ) {
        issueSection = "sampling";
      }
    }
  }
  const urlIssue =
    baseUrlIssue(draft.provider_info.base_url) ||
    (urlTouched && !draft.provider_info.base_url ? "baseUrlRequired" : undefined);
  const modelIdRequired =
    !draft.request_model_id &&
    (nameTouched || (!!draft.provider_info.base_url && !!selectedModelKey));
  const nameIssue =
    draft.request_model_id.length > 100
      ? "modelIdLength"
      : modelIdRequired ? "modelIdRequired" : undefined;
  const fieldFeedback = (field: string, error?: string) =>
    error
      ? {
          validateStatus: "error" as const,
          help: (
            <span id={`${fieldId}-${field}`} role="alert">
              {error}
            </span>
          ),
        }
      : {};
  const sectionFeedback = (section: string) =>
    issueSection === section && (
      <p role="alert" className="mt-2 break-words text-xs text-destructive">
        {previewDiagnostic}
      </p>
    );
  const sampling = outletSamplingValues(values, view?.parameter_values);
  const samplingRules = outletSamplingRules(view?.field_specs ?? []);
  const ready =
    !invalidKey &&
    !urlIssue &&
    !nameIssue &&
    !switchingProfile &&
    headersValid &&
    samplingComplete(sampling, samplingRules) &&
    (providerKey === "__custom__" ||
      !!provider ||
      (!!editing && !selectionChanged)) &&
    (!modelKey ||
      modelKey === "__other__" ||
      !!model ||
      (!!editing && !selectionChanged)) &&
    !!draft.request_model_id &&
    !!draft.provider_info.base_url.trim() &&
    !!preview.data &&
    settledDraft &&
    !refreshingCatalog &&
    !preview.isFetching &&
    !preview.isError &&
    parsedExtras !== null;
  const [checking, setChecking] = useState(false);
  const [checkResult, setCheckResult] = useState<
    Pick<ModelOutletValidationResponse, "ok" | "error"> & {
      fingerprint: string;
      connect_status?: "available" | "unavailable";
    }
  >();
  const checkGeneration = useRef(0);
  const checkController = useRef<AbortController | null>(null);
  const checkDraftIdentity = Object.fromEntries(
    Object.entries(draft).filter(([key]) => key !== "display_name")
  );
  const checkFingerprint = JSON.stringify([
    checkDraftIdentity,
    editing ? headers : undefined,
    sampling,
    apiKey,
    editing?.config_revision,
    // Reselecting an unchanged key can adopt a newer catalog definition.
    editing ? makeEditPatch(draft).profile_selection : undefined,
  ]);
  const currentCheckResult =
    checkResult?.fingerprint === checkFingerprint ? checkResult : undefined;
  useEffect(() => {
    checkGeneration.current += 1;
    checkController.current?.abort();
    setCheckResult(undefined);
    return () => {
      checkController.current?.abort();
    };
  }, [checkFingerprint, apiKey]);
  const checkDraft = async () => {
    if (!ready || !preview.data || checking) return;
    const generation = checkGeneration.current;
    const controller = new AbortController();
    controller.signal.addEventListener(
      "abort",
      () => {
        setChecking(false);
        setCheckResult(undefined);
      },
      { once: true }
    );
    checkController.current = controller;
    setChecking(true);
    setCheckResult(undefined);
    try {
      const result = await validateModelOutlet(
        editing
          ? {
              outlet_id: editing.model_id,
              expected_revision: editing.config_revision,
              patch: makeEditPatch(draft),
            }
          : {
              draft: {
                ...draft,
                parameter_values: sampling,
                catalog_revision: preview.data.catalog_revision,
                api_key: apiKey.trim() || null,
              },
            },
        controller.signal
      );
      if (!controller.signal.aborted && generation === checkGeneration.current)
        setCheckResult({
          ok: result.ok,
          fingerprint: checkFingerprint,
          connect_status: result.ok ? "available" : "unavailable",
          error: result.ok ? null : (result.error ?? modelCheckFailure(null)),
        });
    } catch (error) {
      if (!controller.signal.aborted && generation === checkGeneration.current)
        setCheckResult({
          ok: false,
          error: modelCheckFailure(error),
          fingerprint: checkFingerprint,
        });
    } finally {
      if (!controller.signal.aborted && generation === checkGeneration.current)
        setChecking(false);
    }
  };
  const reviewFailed = useRef(false);
  const save = useMutation({
    onMutate: () => {
      reviewFailed.current = false;
      onPendingChange(true);
    },
    onSettled: () => onPendingChange(false),
    mutationFn: async (connectStatus?: "available" | "unavailable") => {
      if (reviewOnly) {
        await confirmModelOutletMigration(
          editing!.model_id,
          editing!.config_revision
        );
        return editing;
      }
      if (!ready || !preview.data)
        throw new Error(t("modelProfile.previewRequired"));
      if (configuration) {
        configuration.onApply({
          ...draft,
          parameter_values: sampling,
          catalog_revision: preview.data.catalog_revision,
        });
        return null;
      }
      if (editing) {
        const saved = await updateModelOutlet(editing.model_id, {
          ...makeEditPatch(draft),
          connect_status: connectStatus,
          grant: grant && toGrantPayload(grant),
        });
        if (reviewMigration) {
          try {
            await confirmModelOutletMigration(
              saved.model_id,
              saved.config_revision
            );
          } catch {
            reviewFailed.current = true;
            message.warning(t("modelMigration.savedReviewFailed"));
          }
        }
        return saved;
      }
      const saved = await createModelOutlet({
        connect_status: connectStatus,
        ...draft,
        parameter_values: sampling,
        catalog_revision: preview.data.catalog_revision,
        api_key: apiKey.trim() || null,
        grant: grant && toGrantPayload(grant),
      });
      return saved;
    },
    onSuccess: (saved) => {
      if (configuration) return;
      if (grant && saved) {
        void queryClient.invalidateQueries({
          queryKey: grantQueryKeys.resource("model", String(saved.model_id)),
        });
        void queryClient.invalidateQueries({ queryKey: ["grants-by-group"] });
        void queryClient.invalidateQueries({ queryKey: ["models"] });
      }
      if (!reviewFailed.current)
        message.success(
          reviewOnly
            ? t("modelMigration.confirmed")
            : editing
              ? t("modelProfile.saved")
              : t("modelConfig.addDialog.batchSuccess", {
                  count: 1,
                  created: 1,
                })
        );
      onSuccess({ name: name.trim(), type: "llm" });
      onDone();
    },
    onError: (error) => {
      message.error(
        t(
          reviewOnly
            ? "modelMigration.confirmFailed"
            : error instanceof ApiError &&
                error.code === "MODEL_DISPLAY_NAME_CONFLICT"
              ? "modelProfile.displayNameConflict"
              : editing
                ? "modelProfile.editFailed"
                : "modelProfile.saveFailed"
        )
      );
    },
  });
  const changeValue = (key: string, value: unknown) =>
    setValues((previous) => ({
      ...previous,
      // The UI's implicit on-state must be explicit when submitting a dependent value.
      ...(thinkingDegreeKeys.includes(key) &&
      value !== undefined &&
      previous.enable_thinking === undefined &&
      view?.field_specs.some((rule) => rule.key === "enable_thinking") &&
      thinkingEnabled(
        view.field_specs,
        { ...view.parameter_values, ...previous },
        (view.capabilities.reasoning as { status?: string } | undefined)
          ?.status === "supported"
      )
        ? { enable_thinking: true }
        : {}),
      [key]: value,
    }));
  const resetValue = (key: string) =>
    setValues((previous) => {
      const next = { ...previous };
      delete next[key];
      return next;
    });
  const inheritedOutputLimit = profileOutputLimit(
    view?.capabilities.context,
    limits.combined_window
  );
  const applyProfile = (key: string | undefined) => {
    setModelKey(key);
    setSelectionChanged(true);
    setResetParameters(!!editing);
    setValues({});
    setLimits({});
    setNativeTools(undefined);
    setThinkingControl("profile_default");
    setThinkingMode(undefined);
    setExtras("[]");
    setExtrasValid(true);
    setProfileSwitchCount((count) => count + 1);
    setReserve(null);
    setTokenizer("");
    if (key === "__other__") setAdvanced(["advanced"]);
  };

  const changeModelProfile = async (key: string | undefined) => {
    const nextKey = key ?? suggestModelProfile(name, models.data?.items ?? [])?.key;
    if (nextKey === selectedModelKey) {
      setModelKey(key);
      setSelectionChanged(true);
      return;
    }
    let hasCustomParameters =
      parsedExtras === null || parsedExtras.length > 0 ||
      reserve !== null || !!tokenizer ||
      thinkingControl !== "profile_default" ||
      (thinkingMode !== undefined && thinkingMode !== "default") ||
      (canEditNativeTools && nativeTools === true);

    if (!hasCustomParameters && (Object.keys(values).length || Object.keys(limits).length)) {
      const savedRefs = !selectionChanged ? editing?.profile.provenance?.atomic_refs : undefined;
      const originalRevisionChanged =
        (savedRefs?.model && savedRefs.model.revision !== draft.model_profile?.revision) ||
        (savedRefs?.provider && savedRefs.provider.revision !== draft.provider_profile?.revision);
      setSwitchingProfile(true);
      try {
        const baseline = originalRevisionChanged ? undefined : await previewModelProfile({
          ...draft,
          selection_mode: editing ? "manual" : draft.selection_mode,
          request_model_id: draft.request_model_id || model?.name || "custom",
          parameter_values: {},
          context_limits: isOther ? otherProfileLimits : undefined,
          context_configuration: undefined,
          thinking_control: "profile_default",
          thinking_mode: undefined,
          native_tool_call_supported: canEditNativeTools ? false : undefined,
          extra_api_parameters: [],
          http_headers: {},
        });
        const defaultContext = baseline?.capabilities.context as typeof limits | undefined;
        hasCustomParameters = !baseline || Object.entries(values).some(
          ([name, value]) =>
            JSON.stringify(value ?? null) !== JSON.stringify(baseline.parameter_values[name] ?? null)
        ) || (Object.keys(limits) as Array<keyof typeof limits>).some(
          (name) => (limits[name] ?? null) !== (defaultContext?.[name] ?? null)
        );
      } catch {
        // When the original defaults cannot be checked, confirm before discarding saved values.
        hasCustomParameters = true;
      } finally {
        setSwitchingProfile(false);
      }
    }

    if (hasCustomParameters) {
      setPendingProfile({ key });
    } else {
      applyProfile(key);
    }
  };
  const field = (rule: ModelParameterRule) => (
    <ModelParameterField
      key={rule.key}
      rule={rule}
      values={values}
      fallbackValues={outletSamplingValues({}, view?.parameter_values)}
      pending={save.isPending}
      onChange={changeValue}
      onReset={resetValue}
    />
  );
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <ModelOutletForm
        layout="vertical"
        disabled={save.isPending || switchingProfile}
        className="min-h-0 flex-1 overflow-y-auto [&_.ant-form-item]:!mb-4 [&_.ant-form-item-label]:!pb-1"
      >
        <div className="grid min-h-0 grid-cols-1 lg:grid-cols-2">
          <div className="min-w-0 p-6">
            {editing && (
              <p className="mb-3 text-xs text-muted-foreground">
                {t("modelProfile.savedProfileVersionHint")}
              </p>
            )}
            <div className="grid grid-cols-2 items-start gap-x-3">
              <Form.Item
                label={t("modelConfig.addDialog.provider")}
                extra={t("modelProfile.appliedProvider", {
                  name:
                    providers.data?.items.find(
                      (item) => item.key === appliedProvider
                    )?.name ??
                    appliedProvider ??
                    t("modelProfile.customProvider"),
                })}
              >
                <Select
                  aria-label={t("modelProfile.provider")}
                  getPopupContainer={(trigger) => trigger.parentElement!}
                  showSearch
                  optionFilterProp="label"
                  value={
                    configuration
                      ? (fullPreview?.selected.provider ?? providerKey)
                      : providerKey
                  }
                  disabled={!!configuration || save.isPending}
                  loading={providers.isLoading}
                  options={[
                    ...(editing &&
                    providerKey !== "__custom__" &&
                    !providers.data?.items.some(
                      (item) => item.key === providerKey
                    )
                      ? [{ value: providerKey, label: providerKey }]
                      : []),
                    ...(providers.data?.items.map((item) => ({
                      value: item.key,
                      label: item.name,
                    })) ?? []),
                    {
                      value: "__custom__",
                      label: t("modelProfile.customProvider"),
                    },
                  ]}
                  onChange={(key) => {
                    setProviderKey(key);
                    setSelectionChanged(true);
                    setThinkingControl("profile_default");
                    setThinkingMode(undefined);
                    const selected = providers.data?.items.find(
                      (item) => item.key === key
                    );
                    if (!baseUrl.trim())
                      setBaseUrl(selected?.suggested_base_url ?? "");
                  }}
                />
              </Form.Item>
              <Form.Item
                label={t("modelConfig.addDialog.modelType")}
                htmlFor="outlet-model-type"
              >
                {typeControl ?? (
                  <Input
                    id="outlet-model-type"
                    disabled
                    value={t("model.type.llm")}
                  />
                )}
              </Form.Item>
            </div>
            <Form.Item
              required
              label={t("modelConfig.addDialog.baseUrl")}
              {...fieldFeedback(
                "url",
                urlIssue && t(`modelProfile.validation.${urlIssue}`)
              )}
            >
              <Input
                aria-label={t("modelProfile.endpoint")}
                aria-invalid={!!urlIssue}
                aria-describedby={urlIssue ? `${fieldId}-url` : undefined}
                value={baseUrl}
                disabled={!!configuration || save.isPending}
                onBlur={() => setUrlTouched(true)}
                onChange={(event) => setBaseUrl(event.target.value)}
              />
            </Form.Item>
            <Form.Item
              label={t("modelProfile.apiKey")}
              extra={
                editing?.has_credential ? t("modelProfile.keepKey") : undefined
              }
              {...fieldFeedback(
                "key",
                invalidKey ? t("modelProfile.replaceWholeKey") : undefined
              )}
            >
              <Input.Password
                aria-label={t("modelProfile.apiKey")}
                aria-invalid={invalidKey}
                aria-describedby={invalidKey ? `${fieldId}-key` : undefined}
                autoComplete="new-password"
                value={apiKey}
                disabled={!!configuration || save.isPending}
                placeholder={
                  configuration
                    ? t("modelProfile.sharedCredential")
                    : t("modelProfile.optionalApiKey")
                }
                visibilityToggle={{
                  visible:
                    !!apiKey.trim() && !maskedKey && !invalidKey && keyVisible,
                  onVisibleChange: setKeyVisible,
                }}
                styles={{
                  suffix: {
                    display:
                      !!apiKey.trim() && !maskedKey && !invalidKey
                        ? "inline-flex"
                        : "none",
                  },
                }}
                onFocus={(event) => {
                  if (maskedKey) event.target.select();
                }}
                onChange={(event) => {
                  const value = event.target.value;
                  if (
                    !value.trim() ||
                    /^\*+$/.test(value) ||
                    value.includes("********")
                  )
                    setKeyVisible(false);
                  setApiKey(value);
                  setKeyEdited(true);
                }}
              />
            </Form.Item>
            <Form.Item
              required
              {...fieldFeedback(
                "model",
                nameIssue && t(`modelProfile.validation.${nameIssue}`)
              )}
              label={
                <span>
                  {t("modelProfile.modelId")}{" "}
                  <span className="ml-1 text-xs font-normal text-muted-foreground">
                    {t("modelConfig.addDialog.modelNameHint")}
                  </span>
                </span>
              }
            >
              <Input
                aria-label={t("modelProfile.requestModel")}
                aria-invalid={!!nameIssue}
                aria-describedby={nameIssue ? `${fieldId}-model` : undefined}
                value={name}
                disabled={!!configuration || save.isPending}
                onBlur={() => setNameTouched(true)}
                onChange={(event) => {
                  setName(event.target.value);
                  if (editing) setSelectionChanged(true);
                }}
              />
            </Form.Item>
            <Form.Item
              label={
                <span className="inline-flex flex-wrap items-baseline gap-x-2">
                  <span>{t("modelProfile.modelProfile")}</span>
                  {!modelKey && model && isApproximateProfile(name, model) && (
                    <span className="text-xs font-normal text-muted-foreground">
                      {t("modelProfile.approximateMatch")}
                    </span>
                  )}
                </span>
              }
            >
              <Select
                aria-label={t("modelProfile.modelProfile")}
                disabled={configuration?.profileLocked}
                getPopupContainer={(trigger) => trigger.parentElement!}
                allowClear
                showSearch
                filterOption={(input, option) => {
                  if (option?.value === "__other__") return true;
                  const item = models.data?.items.find(
                    (item) => item.key === option?.value
                  );
                  return item
                    ? matchesProfileKeywords(input, item)
                    : String(option?.label ?? "").includes(input);
                }}
                value={selectedModelKey}
                placeholder={t("modelProfile.chooseProfile")}
                loading={models.isLoading}
                options={[
                  ...(editing &&
                  modelKey &&
                  modelKey !== "__other__" &&
                  !models.data?.items.some((item) => item.key === modelKey)
                    ? [{ value: modelKey, label: modelKey }]
                    : []),
                  ...(models.data?.items.map((item) => ({
                    value: item.key,
                    label: item.name,
                  })) ?? []),
                  { value: "__other__", label: t("modelProfile.otherProfile") },
                ]}
                onSelect={(key) => {
                  if (key === selectedModelKey) changeModelProfile(key);
                }}
                onChange={changeModelProfile}
              />
              {sectionFeedback("profile")}
            </Form.Item>
            <Form.Item label={t("modelConfig.addDialog.displayName")}>
              <Input
                aria-label={t("modelProfile.displayName")}
                value={displayName}
                placeholder={name}
                onChange={(event) => setDisplayName(event.target.value)}
              />
            </Form.Item>
            {!configuration && (
              <ModelRequestSettings
                headers={headers}
                onHeadersChange={(value) => {
                  setHeaders(value);
                  setHeadersEdited(true);
                }}
                onHeadersValidityChange={setHeadersValid}
                activeKey={advanced}
                onChange={(keys) =>
                  setAdvanced(typeof keys === "string" ? [keys] : keys)
                }
                sslVerify={sslVerify}
                onSslVerifyChange={setSslVerify}
                timeout={timeout}
                onTimeoutChange={setTimeoutValue}
                pending={save.isPending}
              />
            )}
            {sectionFeedback("headers")}
          </div>
          <ModelParameterPanel
            hasModel={hasModel}
            source={model?.name ?? (isOther ? undefined : initial?.model_profile?.key)}
            pending={save.isPending}
            onReset={() => {
              setResetParameters(true);
              setValues({});
              setLimits({});
              if (canEditNativeTools) setNativeTools(undefined);
              setThinkingControl("profile_default");
              setThinkingMode(undefined);
            }}
            sampling={
              <div className="grid grid-cols-2 gap-x-3">
                {samplingRules.map(field)}
                <p className="col-span-2 text-xs text-muted-foreground">
                  {t("modelProfile.serviceSamplingDefault")}
                </p>
                {(view?.field_specs ?? [])
                  .filter(
                    (rule) =>
                      rule.visible &&
                      !["temperature", "top_p", "max_output_tokens"].includes(
                        rule.key
                      ) &&
                      rule.ui_group !== "reasoning"
                  )
                  .map(field)}
                {issueSection === "sampling" && (
                  <div className="col-span-2">{sectionFeedback("sampling")}</div>
                )}
              </div>
            }
            thinking={
              <div className="space-y-3">
                <ModelThinkingSettings
                  layout="panel"
                  reasoningSupported={reasoningSupported}
                  canDisable={
                    (
                      view?.capabilities.reasoning as
                        { can_disable?: boolean | null } | undefined
                    )?.can_disable
                  }
                  prefillReady={
                    !!preview.data &&
                    !preview.isFetching &&
                    settledDraft
                  }
                  rules={view?.field_specs ?? []}
                  values={values}
                  defaults={view?.parameter_values}
                  mode={thinkingMode}
                  pending={save.isPending}
                  onToggle={(enabled) => {
                    if (
                      !(view?.field_specs ?? []).some(
                        (rule) => rule.key === "enable_thinking" && rule.visible
                      )
                    )
                      setThinkingControl(
                        thinkingControl === "profile_default"
                          ? "enable_thinking"
                          : thinkingControl
                      );
                    setValues((previous) => {
                      const next = {
                        ...previous,
                        enable_thinking: enabled,
                      };
                      if (!enabled)
                        thinkingDegreeKeys.forEach(
                          (key) => delete (next as Record<string, unknown>)[key]
                        );
                      return next;
                    });
                  }}
                  onModeChange={(mode) => {
                    setThinkingMode(mode);
                    setValues((previous) => {
                      const next = { ...previous };
                      thinkingDegreeKeys.forEach((key) => delete next[key]);
                      return next;
                    });
                  }}
                  onValueChange={(key, value) =>
                    value === undefined
                      ? resetValue(key)
                      : changeValue(key, value)
                  }
                />
                {outletThinkingEnabled && view &&
                  ("selected" in view
                    ? view.selected.provider === null
                    : !editing?.profile.provider_key) &&
                  view.field_specs.some(
                    (rule) => rule.key === "enable_thinking" && rule.editable
                  ) && (
                    <details className="rounded-md border border-border px-3">
                      <summary className="cursor-pointer py-2 text-sm">
                        {t("modelProfile.thinkingControl")}
                      </summary>
                      <p className="mb-2 text-xs text-muted-foreground">
                        {t("modelProfile.thinkingControlHelp")}
                      </p>
                      <ul className="mb-3 list-disc space-y-1 ps-5 text-xs text-muted-foreground">
                        {(["enable_thinking", "thinking_type", "chat_template"] as const).map((format) => (
                          <li key={format}>{t(`modelProfile.thinkingFormatExample.${format}`)}</li>
                        ))}
                      </ul>
                      <Form.Item>
                        <Select
                          aria-label={t("modelProfile.thinkingControl")}
                          value={thinkingControl}
                          disabled={save.isPending}
                          onChange={(format: ThinkingControlFormat) =>
                            setThinkingControl(format)
                          }
                          options={(
                            [
                              "profile_default",
                              "enable_thinking",
                              "thinking_type",
                              "chat_template",
                            ] as const
                          ).map((format) => ({
                            value: format,
                            label: t(`modelProfile.thinkingFormat.${format}`),
                          }))}
                          getPopupContainer={(trigger) => trigger.parentElement!}
                        />
                      </Form.Item>
                    </details>
                  )}
                {sectionFeedback("thinking")}
              </div>
            }
            tools={
              <Form.Item
                label={t("modelProfile.nativeTools")}
                tooltip={t("modelProfile.nativeToolsHelp")}
                className="!mb-0"
              >
                <Tooltip
                  title={
                    !canEditNativeTools &&
                    t(
                      nativeToolsEnabled
                        ? "modelProfile.nativeToolsLockedOn"
                        : "modelProfile.nativeToolsLockedOff"
                    )
                  }
                  trigger={["hover", "focus"]}
                >
                  <span
                    className={
                      canEditNativeTools
                        ? "inline-flex"
                        : "inline-flex cursor-not-allowed [&>button]:pointer-events-none"
                    }
                    tabIndex={canEditNativeTools ? undefined : 0}
                  >
                    <Switch
                      aria-label={t("modelProfile.nativeTools")}
                      checked={nativeToolsEnabled}
                      disabled={save.isPending || !canEditNativeTools}
                      onChange={setNativeTools}
                    />
                  </span>
                </Tooltip>
                {sectionFeedback("tools")}
              </Form.Item>
            }
            capacity={
              <>
                <ModelCapacityFields
                  contextWindow={
                    draft.context_limits?.combined_window ??
                    (
                      view?.capabilities?.context as
                        { combined_window?: number } | undefined
                    )?.combined_window
                  }
                  outputLimit={
                    draft.context_limits?.output_limit ?? inheritedOutputLimit ?? null
                  }
                  onChange={(key, value) => {
                    const next = { ...limits };
                    if (value === null) delete next[key];
                    else next[key] = value;
                    setLimits(next);
                  }}
                />
                {sectionFeedback("capacity")}
              </>
            }
            requestParameters={
              <>
                <RequestParametersEditor
                  key={profileSwitchCount}
                  value={extras}
                  onChange={setExtras}
                  onValidityChange={setExtrasValid}
                  disabled={save.isPending}
                />
                {sectionFeedback("request")}
              </>
            }
          />
        </div>
        {!configuration && !reviewOnly && (
          <div className="border-t px-6 py-3">
            <ModelGrantSettings
              key={editing?.model_id ?? "new"}
              resourceId={editing ? String(editing.model_id) : undefined}
              tenantId={user?.tenantId}
              value={grant}
              onChange={setGrant}
              disabled={save.isPending || switchingProfile}
            />
          </div>
        )}
      </ModelOutletForm>
      <div
        data-slot="model-outlet-feedback"
        className="shrink-0 space-y-2 border-t px-6 py-2 empty:hidden"
      >
        {previewConflict ? (
          <Alert
            type="warning"
            showIcon
            title={t("modelProfile.catalogChanged")}
            description={t("modelProfile.catalogChangedDetail")}
            action={
              <Button
                size="small"
                loading={refreshingCatalog}
                onClick={refreshCatalog}
              >
                {t("modelProfile.refreshCatalog")}
              </Button>
            }
          />
        ) : previewError && !issueSection ? (
          <Alert
            type="error"
            showIcon
            title={t("modelProfile.previewFailed")}
            description={previewDiagnostic ?? t(
              previewUnavailable
                ? "modelProfile.validation.previewConnection"
                : "modelProfile.validation.previewDetails"
            )}
          />
        ) : preview.isFetching && !urlIssue && !nameIssue ? (
          <p role="status" className="text-xs text-muted-foreground">
            {t("modelProfile.previewLoading")}
          </p>
        ) : null}
        {(providers.isError || models.isError) && (
          <Alert type="warning" showIcon title={t("modelProfile.catalogFailed")} />
        )}
      </div>
      <div className="flex shrink-0 items-center justify-between gap-3 border-t px-6 py-4">
        <div className="flex flex-wrap items-center gap-3">
          {!configuration && (
            <>
              <Button
                icon={<ShieldCheck className="h-4 w-4" />}
                loading={checking}
                disabled={!ready || save.isPending}
                onClick={() => void checkDraft()}
              >
                {t("modelConfig.editDialog.checkConnectivity")}
              </Button>
              {currentCheckResult?.ok && (
                <span role="status" className="text-xs text-emerald-600">
                  {t("model.status.available")}
                </span>
              )}
              <ModelCheckSummary
                issues={
                  currentCheckResult?.error
                    ? { draft: currentCheckResult.error }
                    : {}
                }
                modelNames={{ draft: name.trim() }}
                onRetry={
                  !checking && ready ? () => void checkDraft() : undefined
                }
                onRetryShared={
                  !checking && ready ? () => void checkDraft() : undefined
                }
              />
            </>
          )}
        </div>
        <div className="flex gap-2">
          <Button disabled={save.isPending} onClick={onDone}>
            {t("common.cancel")}
          </Button>
          <Button
            type="primary"
            disabled={switchingProfile || (!ready && !reviewOnly)}
            className="disabled:opacity-50"
            loading={save.isPending}
            onClick={() => save.mutate(currentCheckResult?.connect_status)}
          >
            {t(
              reviewOnly
                ? "modelMigration.confirm"
                : configuration || editing
                  ? reviewMigration
                    ? "modelMigration.saveAndConfirm"
                    : "common.save"
                  : "modelConfig.addDialog.submit"
            )}
          </Button>
        </div>
      </div>
      <Modal
        open={pendingProfile !== null}
        centered
        getContainer={false}
        title={t("modelProfile.switchProfileTitle")}
        okText={t("modelProfile.switchProfileConfirm")}
        cancelText={t("common.cancel")}
        onOk={() => {
          if (pendingProfile) applyProfile(pendingProfile.key);
          setPendingProfile(null);
        }}
        onCancel={() => setPendingProfile(null)}
      >
        {t("modelProfile.switchProfileDescription")}
      </Modal>
    </div>
  );
}
