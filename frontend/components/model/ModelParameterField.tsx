// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useRef, useState } from "react";
import { Check, RotateCcw } from "lucide-react";
import { App, Form, Input, InputNumber, Select, Switch, Button, ConfigProvider } from "antd";
import { useTranslation } from "react-i18next";

import { SamplingInput } from "./SamplingInput";
import { cn } from "@/lib/utils";
import { isSamplingField, validSampling } from "@/lib/modelSamplingParameters";
import { formatThinkingBudget, parseThinkingBudget } from "@/lib/thinkingBudget";
import type { ModelParameterRule } from "@/types/modelProfile";

function formatBudgetInput(
  tokens: number | string | undefined,
  { input, userTyping }: { input: string; userTyping: boolean }
) {
  return userTyping ? input : formatThinkingBudget(tokens);
}

interface ModelParameterFieldProps {
  rule: ModelParameterRule;
  values: Record<string, unknown>;
  fallbackValues?: Record<string, unknown>;
  pending?: boolean;
  resetLabel?: string;
  label?: string;
  hideReset?: boolean;
  scope?: "outlet" | "conversation";
  inModelSelector?: boolean;
  hideThinkingHint?: boolean;
  onChange: (key: string, value: unknown) => void;
  onReset: (key: string) => void;
}

export function ModelParameterField({
  rule,
  values,
  fallbackValues = {},
  pending = false,
  resetLabel,
  label,
  hideReset = false,
  scope = "outlet",
  inModelSelector = false,
  hideThinkingHint = false,
  onChange,
  onReset,
}: ModelParameterFieldProps) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const effort = rule.key === "reasoning_effort";
  const budget = rule.key === "reasoning_budget_tokens";
  const thinkingDegree = effort || budget;
  const compactBudget = inModelSelector && budget;
  const resetOnLeft = inModelSelector || (thinkingDegree && scope === "conversation");
  const value = Object.hasOwn(values, rule.key)
    ? values[rule.key]
    : fallbackValues[rule.key];
  const [budgetDraft, setBudgetDraft] = useState<number | null>();
  const budgetText = useRef<string | undefined>(undefined);
  const minimum = typeof rule.schema.minimum === "number" ? rule.schema.minimum : undefined;
  const maximum = typeof rule.schema.maximum === "number" ? rule.schema.maximum : undefined;
  const parseBudget = (text: string) => {
    const tokens = parseThinkingBudget(text);
    if (typeof tokens === "number" && (tokens < (minimum ?? 0) || tokens > (maximum ?? Infinity)))
      return undefined;
    return tokens;
  };
  const commitBudget = (next: number | null | undefined) => {
    budgetText.current = undefined;
    setBudgetDraft(undefined);
    if (next === undefined) return;
    if (next !== null) {
      if (next !== value) onChange(rule.key, next);
    } else if (Object.hasOwn(values, rule.key)) {
      onReset(rule.key);
    }
  };
  const commitTypedBudget = () => {
    if (budgetText.current === undefined) return;
    const next = parseBudget(budgetText.current);
    if (next === undefined) message.error(t("modelProfile.thinkingBudgetInvalid"));
    commitBudget(next);
  };
  const samplingField = isSamplingField(rule.key) ? rule.key : undefined;
  const optionalSampling =
    scope === "outlet" &&
    samplingField !== undefined &&
    !rule.required;
  const inlineClear =
    !rule.required &&
    ((scope === "outlet" && (thinkingDegree || !!samplingField)) ||
      (inModelSelector && thinkingDegree));
  const showClear = inlineClear &&
    (scope === "outlet" || Object.hasOwn(values, rule.key));
  const clearControl = { label: t("modelProfile.clearParameter") };
  const disabled =
    !rule.editable || !rule.allowed_scopes.includes(scope) || pending;
  const options = rule.schema.enum;
  const types = [rule.schema.type].flat();
  const effortLabel = (option: unknown) =>
    t(`modelProfile.thinkingLevel.${String(option)}`, { defaultValue: String(option) });
  let control;
  if (Array.isArray(options))
    control = (
      <Select
        className={
          inModelSelector
            ? cn(
                "!w-auto max-w-full [&_.ant-select-content]:justify-end [&_.ant-select-placeholder]:text-right [&.ant-select-disabled]:!bg-transparent",
                effort ? "min-w-16" : "min-w-0"
              )
            : undefined
        }
        variant={inModelSelector ? "borderless" : "outlined"}
        placeholder={
          inModelSelector
            ? t("modelProfile.thinkingModeOption.default")
            : undefined
        }
        popupMatchSelectWidth={inModelSelector ? false : undefined}
        menuItemSelectedIcon={
          inModelSelector && rule.key === "reasoning_effort" ? (
            <Check aria-hidden="true" className="ms-2 size-4" />
          ) : undefined
        }
        styles={
          inModelSelector
            ? {
                root: { paddingInline: 4 },
                content: { marginInlineEnd: 4, textAlign: "right" },
                clear: { insetInlineEnd: 4 },
                popup: {
                  root: {
                    zIndex: 1200,
                    minWidth: 112,
                    maxWidth: "calc(100vw - 24px)",
                  },
                },
              }
            : undefined
        }
        getPopupContainer={(trigger) =>
          inModelSelector ? document.body : trigger.parentElement!
        }
        popupRender={
          inModelSelector
            ? (menu) => <div data-model-effort-popup>{menu}</div>
            : undefined
        }
        aria-label={label ?? rule.key}
        allowClear={
          showClear || (samplingField !== undefined && !rule.required)
            ? clearControl
            : false
        }
        status={
          samplingField !== undefined && !validSampling(samplingField, value, rule.schema)
            ? "error"
            : undefined
        }
        value={value === undefined || (effort && value === null) ? undefined : JSON.stringify(value)}
        disabled={disabled}
        options={options
          .filter(
            (option) =>
              (!effort || option != null) &&
              (samplingField === undefined ||
                (option != null && validSampling(samplingField, option, rule.schema)))
          )
          .map((option) => ({
            value: JSON.stringify(option),
            label: effort ? effortLabel(option) : String(option),
          }))}
        onChange={(selected) => {
          if (selected !== undefined) onChange(rule.key, JSON.parse(selected));
          else if (optionalSampling) onChange(rule.key, null);
          else onReset(rule.key);
        }}
      />
    );
  else if (samplingField !== undefined)
    control = (
      <SamplingInput
        field={samplingField}
        label={label ?? rule.key}
        value={scope === "outlet" ? value : values[rule.key]}
        inherited={
          scope === "conversation" ? fallbackValues[rule.key] : undefined
        }
        schema={rule.schema}
        disabled={disabled}
        showAllowedRange={scope === "outlet"}
        allowClear={inlineClear}
        onChange={(next) => {
          if (next !== null || optionalSampling) onChange(rule.key, next);
          else onReset(rule.key);
        }}
      />
    );
  else if (types.includes("boolean"))
    control = (
      <Switch
        aria-label={label ?? rule.key}
        checked={value === true}
        disabled={disabled}
        onChange={(checked) => onChange(rule.key, checked)}
      />
    );
  else if (types.some((type) => type === "number" || type === "integer"))
    control = (
      <InputNumber
        className={compactBudget ? "!w-28 !min-w-0 shrink" : "!w-full"}
        styles={
          compactBudget
            ? {
                root: { paddingInline: "2px 0" },
                input: {
                  flex: 1,
                  minWidth: 0,
                  paddingInline: "0 3px",
                  textAlign: "right",
                },
                suffix: { marginInline: "0 3px" },
                actions: { position: "static", flexShrink: 0, height: "auto" },
              }
            : undefined
        }
        suffix={budget && scope === "outlet" ? "Tokens" : undefined}
        aria-label={label ?? rule.key}
        value={
          compactBudget && budgetDraft !== undefined
            ? budgetDraft
            : typeof value === "number" ? value : null
        }
        placeholder={compactBudget ? t("modelProfile.thinkingModeOption.default") : undefined}
        allowClear={showClear && clearControl}
        disabled={disabled}
        min={minimum}
        max={maximum}
        precision={
          types.includes("integer") && !types.includes("number") ? 0 : undefined
        }
        parser={compactBudget ? (text) => {
          const parsed = parseBudget(text ?? "");
          return parsed === null ? "" : parsed ?? Number.NaN;
        } : undefined}
        formatter={compactBudget ? formatBudgetInput : undefined}
        onInput={compactBudget ? (text) => { budgetText.current = text; } : undefined}
        onChange={(next) => {
          if (compactBudget) setBudgetDraft(next === null ? null : Number(next));
          else if (next !== null || (!budget && types.includes("null")))
            onChange(rule.key, next);
          else onReset(rule.key);
        }}
        onStep={compactBudget ? (tokens) => commitBudget(Number(tokens)) : undefined}
        onClear={compactBudget ? () => commitBudget(null) : undefined}
        onPressEnter={compactBudget ? (event) => {
          event.preventDefault();
          commitTypedBudget();
        } : undefined}
      />
    );
  else if (rule.schema.type === "object" || rule.schema.type === "array")
    control = (
      <Input.TextArea
        aria-label={label ?? rule.key}
        value={
          typeof value === "string"
            ? value
            : value === undefined
              ? ""
              : JSON.stringify(value)
        }
        disabled={disabled}
        rows={2}
        onChange={(event) => {
          try {
            onChange(rule.key, JSON.parse(event.target.value));
          } catch {
            onChange(rule.key, event.target.value);
          }
        }}
      />
    );
  else
    control = (
      <Input
        aria-label={label ?? rule.key}
        value={
          typeof value === "string"
            ? value
            : value === undefined
              ? ""
              : JSON.stringify(value)
        }
        disabled={disabled}
        onChange={(event) => onChange(rule.key, event.target.value)}
      />
    );
  const reset = !hideReset &&
    !inlineClear &&
    Object.hasOwn(values, rule.key) &&
    !disabled &&
    !(scope === "outlet" && rule.required) && (
      <Button
        className="!w-8 !shrink-0 !px-0"
        aria-label={resetLabel ?? t("modelProfile.reset")}
        title={resetLabel ?? t("modelProfile.reset")}
        icon={<RotateCcw size={14} />}
        onClick={() => onReset(rule.key)}
      />
    );
  return (
    <Form.Item
      required={scope === "outlet" && rule.required}
      label={
        label ??
        t(`modelProfile.parameterLabel.${rule.key}`, {
          defaultValue: rule.key,
        })
      }
    >
      <div
        className={
          inModelSelector && !inlineClear
            ? "grid min-h-8 grid-cols-[2rem_minmax(0,1fr)] items-center gap-2"
            : "flex min-h-8 items-center gap-2 [&>.ant-select]:w-full [&>.ant-select]:min-w-0 [&>.ant-input-number]:min-w-0 [&>.ant-switch]:shrink-0"
        }
      >
        {resetOnLeft && reset}
        {inModelSelector ? (
          <div className={cn("flex min-w-0 justify-end", inlineClear ? "w-full" : "col-start-2 row-start-1")}>
            {compactBudget ? (
              <div
                className="flex min-w-0 items-center gap-1.5"
                onBlur={(event) => {
                  if (!event.currentTarget.contains(event.relatedTarget)) commitTypedBudget();
                }}
              >
                <ConfigProvider theme={{ components: { InputNumber: { handleVisible: true } } }}>
                  {control}
                </ConfigProvider>
                <span className="shrink-0 text-xs text-muted-foreground">Tokens</span>
              </div>
            ) : control}
          </div>
        ) : control}
        {!resetOnLeft && reset}
      </div>
      {thinkingDegree && !hideThinkingHint && (
        <ThinkingDegreeHint rule={rule} value={value} className="mt-1" />
      )}
    </Form.Item>
  );
}

export function ThinkingDegreeHint({
  rule,
  value,
  className,
}: {
  rule: ModelParameterRule;
  value: unknown;
  className?: string;
}) {
  const { t } = useTranslation();
  if (value != null || rule.required) return null;

  const { enum: options, minimum, maximum } = rule.schema;
  let domain = "";
  if (rule.key === "reasoning_effort" && Array.isArray(options)) {
    const choices = options
      .filter((option) => option != null)
      .map((option) =>
        t(`modelProfile.thinkingLevel.${String(option)}`, {
          defaultValue: String(option),
        })
      )
      .join(t("modelProfile.thinkingChoiceSeparator"));
    if (choices) domain = t("modelProfile.thinkingEffortChoices", { choices });
  } else if (rule.key === "reasoning_budget_tokens") {
    if (typeof minimum === "number" && typeof maximum === "number")
      domain = t("modelProfile.thinkingBudgetRange", { minimum, maximum });
    else if (typeof minimum === "number")
      domain = t("modelProfile.thinkingBudgetMinimum", { minimum });
    else if (typeof maximum === "number")
      domain = t("modelProfile.thinkingBudgetMaximum", { maximum });
  }

  return (
    <p className={cn("text-xs text-muted-foreground", className)}>
      {domain} {t("modelProfile.thinkingBlankUsesDefault")}
    </p>
  );
}
