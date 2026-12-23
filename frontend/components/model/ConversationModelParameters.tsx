// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useRef, useState } from "react";
import {
  parameterIsActive,
  MODEL_TOKEN_LIMIT_KEYS,
} from "@/lib/modelParameterLayers";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, App, Form, Spin, Button } from "antd";
import { useTranslation } from "react-i18next";
import {
  ModelParameterPopover,
  ModelSamplingFields,
} from "@/components/chat/ModelParameterSettings";
import {
  thinkingEnabled,
  thinkingDisplayState,
  enabledThinkingEffort,
} from "./ModelThinkingSettings";
import { ModelThinkingToggle } from "@/components/chat/ModelThinkingToggle";

import {
  getModelOutlet,
  getConversationModelPreferences,
  patchConversationModelPreferences,
} from "@/services/modelProfileService";
import {
  acknowledgeModelDrafts,
  enqueueConversationPreferenceSave,
  patchModelDraft,
  readModelDraft,
} from "@/lib/conversationModelDrafts";
import { cn } from "@/lib/utils";
import type { ConversationModelPreferenceView } from "@/types/modelProfile";
import type { ModelParameterValue } from "@/types/modelParameterSettings";
import { ModelParameterField } from "./ModelParameterField";
import { modelPreferenceErrorMessage } from "@/lib/modelPreferenceErrors";
import { formatThinkingBudget } from "@/lib/thinkingBudget";

function preferenceDefaults(
  saved: ConversationModelPreferenceView | undefined,
  conversationId: number | undefined,
  agentDefaults: Record<string, unknown>
) {
  // Saved views already include normalized Agent defaults on the server.
  return conversationId
    ? (saved?.defaults ?? {})
    : { ...saved?.defaults, ...agentDefaults };
}

function usePreferenceView({
  conversationId,
  draftScope,
  modelId,
}: {
  conversationId?: number;
  draftScope?: string;
  modelId: number;
}) {
  const queryKey = [
    "conversation-model-preferences",
    conversationId ?? draftScope,
    modelId,
  ];
  const query = useQuery({
    queryKey,
    queryFn: async ({ signal }) => {
      if (conversationId)
        return getConversationModelPreferences(conversationId, modelId, signal);
      const outlet = await getModelOutlet(modelId, signal);
      return {
        config_revision: outlet.config_revision,
        parameter_values: readModelDraft(draftScope!, modelId),
        defaults: outlet.profile.parameter_values,
        field_specs: outlet.field_specs ?? outlet.profile.parameter_rules,
        issues: [],
        output_limit: outlet.profile.capabilities?.context?.output_limit,
        reasoning_status: outlet.profile.capabilities?.reasoning?.status,
        reasoning_can_disable:
          outlet.profile.capabilities?.reasoning?.can_disable,
      } satisfies ConversationModelPreferenceView;
    },
    enabled: Boolean(conversationId || draftScope),
    select: (saved) => {
      if (!conversationId || !draftScope) return saved;
      const retained = readModelDraft(draftScope, modelId, conversationId);
      return Object.keys(retained).length
        ? {
            ...saved,
            parameter_values: { ...saved.parameter_values, ...retained },
          }
        : saved;
    },
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    staleTime: 0,
  });
  return { query, queryKey };
}

function activeThinkingDegree(
  saved: ConversationModelPreferenceView,
  values: Record<string, unknown>
) {
  const rules = saved.field_specs.filter(
    (rule) =>
      ["reasoning_effort", "reasoning_budget_tokens"].includes(rule.key) &&
      rule.visible &&
      rule.allowed_scopes.includes("conversation") &&
      parameterIsActive(rule.condition, values)
  );
  return rules.find((rule) => Object.hasOwn(values, rule.key)) ?? rules[0];
}

/** The trigger summary observes the same query as the expanded controls. */
export function ConversationModelParameterSummary({
  conversationId,
  draftScope,
  modelId,
  agentDefaults = {},
}: {
  conversationId?: number;
  draftScope?: string;
  modelId: number;
  agentDefaults?: Record<string, unknown>;
}) {
  const { t } = useTranslation();
  const { query } = usePreferenceView({ conversationId, draftScope, modelId });
  if (!query.data || query.isError || query.data.issues.length) return null;
  const values = {
    ...preferenceDefaults(query.data, conversationId, agentDefaults),
    ...query.data.parameter_values,
  };
  if (
    !thinkingEnabled(
      query.data.field_specs,
      values,
      query.data.reasoning_status === "supported"
    )
  )
    return null;
  const degree = activeThinkingDegree(query.data, values);
  const effort =
    degree?.key === "reasoning_effort" ? values.reasoning_effort : undefined;
  const budget =
    degree?.key === "reasoning_budget_tokens"
      ? values.reasoning_budget_tokens
      : undefined;
  const text =
    typeof effort === "string"
      ? t(`modelProfile.thinkingLevel.${effort}`, { defaultValue: effort })
      : typeof budget === "number"
        ? `${formatThinkingBudget(budget)} Tokens`
        : degree
          ? t("modelProfile.thinkingModeOption.default")
          : undefined;
  return text ? (
    <span className="shrink-0 text-muted-foreground">{text}</span>
  ) : null;
}

export function ConversationModelParameters({
  conversationId,
  draftScope,
  modelId,
  disabled,
  agentDefaults = {},
}: {
  conversationId?: number;
  draftScope?: string;
  modelId: number;
  disabled?: boolean;
  agentDefaults?: Record<string, unknown>;
}) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const client = useQueryClient();
  const { query, queryKey } = usePreferenceView({
    conversationId,
    draftScope,
    modelId,
  });
  const savePreferences = async (request: {
    parameter_values: Record<string, unknown>;
    delete_parameters: string[];
  }) => {
    if (conversationId) {
      const fields = [...Object.keys(request.parameter_values), ...request.delete_parameters];
      await enqueueConversationPreferenceSave(conversationId, modelId, fields, async () => {
        // A stopped first turn can leave dependent fields (e.g. thinking and effort) unsaved.
        const retained = draftScope
          ? readModelDraft(draftScope, modelId, conversationId)
          : {};
        const values = { ...retained, ...request.parameter_values };
        for (const key of request.delete_parameters) delete values[key];
        await patchConversationModelPreferences(conversationId, modelId, {
          ...request,
          parameter_values: values,
        });
        if (draftScope && Object.keys(retained).length) {
          acknowledgeModelDrafts(draftScope, { [modelId]: retained });
        }
      });
    } else if (draftScope)
      patchModelDraft(
        draftScope,
        modelId,
        request.parameter_values,
        request.delete_parameters
      );
    else throw new Error("MODEL_PREFERENCE_SCOPE_MISSING");
    await client.invalidateQueries({
      queryKey: conversationId
        ? ["conversation-model-preferences", conversationId]
        : queryKey,
    });
  };
  const quick = useMutation({
    mutationFn: ({
      key,
      value,
      reset = false,
    }: {
      key: string;
      value?: unknown;
      reset?: boolean;
    }) => {
      const removed =
        key === "enable_thinking" && value === false
          ? query
              .data!.field_specs.filter(
                (rule) =>
                  ["reasoning_effort", "reasoning_budget_tokens"].includes(
                    rule.key
                  ) &&
                  rule.editable &&
                  rule.allowed_scopes.includes("conversation")
              )
              .map((rule) => rule.key)
          : [];
      const values: Record<string, unknown> = reset ? {} : { [key]: value };
      return savePreferences({
        parameter_values: values,
        delete_parameters: reset ? [key] : removed,
      });
    },
    onError: (error) => {
      message.error(modelPreferenceErrorMessage(error, t));
    },
  });
  const saved = query.data;
  const defaults = preferenceDefaults(saved, conversationId, agentDefaults);
  const effective = { ...defaults, ...saved?.parameter_values };
  const state = thinkingDisplayState(
    saved?.field_specs ?? [],
    effective,
    saved?.reasoning_status === "supported"
  );
  const thinkingRule = saved?.field_specs.find(
    (rule) =>
      rule.key === "enable_thinking" &&
      rule.visible &&
      rule.editable &&
      rule.allowed_scopes.includes("conversation")
  );
  const effortRule =
    state.offEffort?.editable &&
    state.offEffort.allowed_scopes.includes("conversation")
      ? state.offEffort
      : undefined;
  const degree = saved ? activeThinkingDegree(saved, effective) : undefined;
  const hasBudget = saved?.field_specs.some(
    (rule) => rule.key === "reasoning_budget_tokens" && rule.visible
  );
  const pending = disabled || quick.isPending || query.isFetching;
  const enabled = state.enabled;
  return (
    <div
      className="shrink-0"
      onKeyDown={(event) => {
        if (event.key === "Enter") event.stopPropagation();
      }}
    >
      <div
        data-slot="model-selector-effort"
        data-model-budget={hasBudget ? "" : undefined}
        className="px-3 pt-1 pb-0"
        title={
          !conversationId && !draftScope
            ? t("modelProfile.loadFailed")
            : undefined
        }
      >
        <ModelThinkingToggle
          key={modelId}
          checked={enabled}
          unavailableReason={
            saved && !state.alwaysOn && !thinkingRule && !effortRule
              ? t("chat.modelSelector.reasoningUnsupported")
              : undefined
          }
          disabled={
            state.alwaysOn ||
            (saved?.reasoning_can_disable === false && enabled) ||
            pending ||
            (!conversationId && !draftScope) ||
            (!thinkingRule && !effortRule) ||
            !!saved?.issues.length
          }
          onChange={(enabled) => {
            if (effortRule) {
              const value = enabled
                ? enabledThinkingEffort(effortRule, defaults)
                : "none";
              if (value !== undefined)
                quick.mutate({ key: "reasoning_effort", value });
            } else quick.mutate({ key: "enable_thinking", value: enabled });
          }}
        />
        {(enabled || !!state.offEffort) && degree && (
          <Form
            layout="horizontal"
            colon={false}
            className={cn(
              "py-1 [contain:inline-size] [&_.ant-form-item]:!mb-0 [&_.ant-form-item-row]:!flex-nowrap [&_.ant-form-item-row]:!items-center [&_.ant-form-item-row]:justify-between [&_.ant-form-item-row]:gap-2 [&_.ant-form-item-label]:!flex-none [&_.ant-form-item-label]:!pb-0 [&_.ant-form-item-label]:!text-left [&_.ant-form-item-label>label]:!h-auto [&_.ant-form-item-label>label]:whitespace-nowrap [&_.ant-form-item-control]:!min-w-0",
              "[&_.ant-form-item-control]:!w-40 [&_.ant-form-item-control]:!flex-[0_1_10rem]"
            )}
          >
            <ModelParameterField
              rule={degree}
              label={
                degree.key === "reasoning_effort"
                  ? t("chat.modelSelector.reasoningEffort")
                  : t("modelProfile.thinkingBudget")
              }
              values={saved?.parameter_values ?? {}}
              fallbackValues={defaults}
              scope="conversation"
              inModelSelector
              hideReset
              hideThinkingHint
              pending={pending}
              onChange={(key, value) => quick.mutate({ key, value })}
              onReset={(key) => quick.mutate({ key, reset: true })}
            />
          </Form>
        )}
      </div>
      <ModelParameterPopover
        disabled={pending || (!conversationId && !draftScope)}
      >
        {() =>
          query.isPending ? (
            <Spin />
          ) : query.isError ? (
            <Alert type="error" title={t("modelProfile.loadFailed")} />
          ) : (
            saved && (
              <PreferenceEditor
                key={`${conversationId}:${modelId}`}
                onSave={savePreferences}
                saved={{ ...saved, defaults }}
              />
            )
          )
        }
      </ModelParameterPopover>
    </div>
  );
}

function PreferenceEditor({
  onSave,
  saved,
}: {
  onSave: (request: {
    parameter_values: Record<string, unknown>;
    delete_parameters: string[];
  }) => Promise<void>;
  saved: ConversationModelPreferenceView;
}) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const values = saved.parameter_values;
  const samplingKeys = ["temperature", "top_p"] as const;
  type SamplingKey = (typeof samplingKeys)[number];
  const [samplingEdits, setSamplingEdits] = useState<ModelParameterValue>({});
  const [samplingErrors, setSamplingErrors] = useState<
    Partial<Record<SamplingKey, unknown>>
  >({});
  const editVersions = useRef(new Map<SamplingKey, symbol>());
  const save = useMutation({
    mutationFn: (patch: {
      parameter_values: Record<string, unknown>;
      delete_parameters: string[];
    }) => onSave(patch),
    onError: (error) => {
      message.error(modelPreferenceErrorMessage(error, t));
    },
  });
  const update = (key: string, value?: unknown) =>
    save.mutate({
      parameter_values: value === undefined ? {} : { [key]: value },
      delete_parameters: value === undefined ? [key] : [],
    });
  const sampling: ModelParameterValue = {
    ...Object.fromEntries(
      samplingKeys
        .filter((key) => Object.hasOwn(values, key))
        .map((key) => [key, values[key]])
    ),
    ...samplingEdits,
  };
  const saveSampling = (
    next: ModelParameterValue,
    fields: readonly SamplingKey[]
  ) => {
    if (!fields.length) return;
    const version = Symbol();
    const updates = Object.fromEntries(
      fields.map((field) => [field, next[field]])
    );
    for (const field of fields) editVersions.current.set(field, version);
    setSamplingEdits((current) => ({ ...current, ...updates }));
    const currentFields = () =>
      fields.filter((field) => editVersions.current.get(field) === version);
    void save
      .mutateAsync({
        parameter_values: Object.fromEntries(
          Object.entries(updates).filter(([, value]) => value !== undefined)
        ),
        delete_parameters: fields.filter((field) => next[field] === undefined),
      })
      .then(() => {
        const confirmed = currentFields();
        for (const field of confirmed) editVersions.current.delete(field);
        setSamplingEdits((current) => {
          const remaining = { ...current };
          for (const field of confirmed) delete remaining[field];
          return remaining;
        });
        setSamplingErrors((current) => {
          const remaining = { ...current };
          for (const field of confirmed) delete remaining[field];
          return remaining;
        });
      })
      .catch((error: unknown) => {
        const failed = currentFields();
        setSamplingErrors((current) => ({
          ...current,
          ...Object.fromEntries(failed.map((field) => [field, error])),
        }));
      });
  };
  const failedSamplingFields = samplingKeys.filter((key) =>
    Object.hasOwn(samplingErrors, key)
  );
  const saveError = failedSamplingFields.length
    ? samplingErrors[failedSamplingFields[0]]
    : save.error;
  const rules = saved.field_specs.filter(
    (rule) =>
      ![
        ...samplingKeys,
        "enable_thinking",
        "reasoning_effort",
        "reasoning_budget_tokens",
        ...MODEL_TOKEN_LIMIT_KEYS,
      ].includes(rule.key) &&
      rule.visible &&
      rule.allowed_scopes.includes("conversation") &&
      (parameterIsActive(rule.condition, { ...saved.defaults, ...values }) ||
        Object.hasOwn(values, rule.key))
  );
  return (
    <div className="space-y-3">
      {!!saved.issues.length && (
        <Alert type="error" title={t("modelProfile.preferencesInvalid")} />
      )}
      <ModelSamplingFields
        value={sampling}
        inheritedValue={saved.defaults}
        defaultValue={{}}
        disabledFields={samplingKeys.filter((key) => {
          const rule = saved.field_specs.find((field) => field.key === key);
          return (
            !rule?.editable || !rule.allowed_scopes.includes("conversation")
          );
        })}
        schemas={Object.fromEntries(
          saved.field_specs
            .filter((rule) => rule.key === "temperature" || rule.key === "top_p")
            .map((rule) => [rule.key, rule.schema])
        )}
        onChange={saveSampling}
      />
      {!!rules.length && (
        <Form
          layout="vertical"
          className="[&_.ant-form-item]:!mb-2 [&_.ant-form-item-label]:!pb-1"
        >
          {rules.map((rule) => (
            <ModelParameterField
              key={rule.key}
              rule={rule}
              values={values}
              fallbackValues={saved.defaults}
              scope="conversation"
              inModelSelector
              pending={save.isPending}
              resetLabel={t("modelProfile.useInheritedDefault")}
              onChange={update}
              onReset={(key) => update(key)}
            />
          ))}
        </Form>
      )}
      {Object.keys(values)
        .filter(
          (key) =>
            !saved.field_specs.some(
              (rule) =>
                rule.key === key &&
                rule.visible &&
                rule.allowed_scopes.includes("conversation") &&
                parameterIsActive(rule.condition, {
                  ...saved.defaults,
                  ...values,
                })
            )
        )
        .map((key) => (
          <Alert
            key={key}
            type="error"
            title={key}
            action={
              <Button onClick={() => update(key)}>{t("common.delete")}</Button>
            }
          />
        ))}
      {(failedSamplingFields.length > 0 || save.isError) && (
        <Alert
          type="error"
          title={modelPreferenceErrorMessage(saveError, t)}
          action={
            <Button
              disabled={save.isPending}
              onClick={() => {
                if (failedSamplingFields.length)
                  saveSampling(sampling, failedSamplingFields);
                else if (save.variables) save.mutate(save.variables);
              }}
            >
              {t("common.retry")}
            </Button>
          }
        />
      )}
    </div>
  );
}
