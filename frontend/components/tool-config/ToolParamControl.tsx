// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useQuery } from "@tanstack/react-query";
import { Input, InputNumber, Select } from "antd";
import { useTranslation } from "react-i18next";
import { ParamSwitch } from "@/components/resource-picker/ParamDialog";
import { getToolParamOptions } from "@/const/agentConfig";
import { MODEL_TYPES } from "@/const/modelConfig";
import { modelService } from "@/services/modelService";
import type { ModelType } from "@/types/modelConfig";
import type { ToolParam, SkillParam } from "@/types/agentConfig";

export const ANALYZE_TOOL_MODEL_TYPES: Record<string, ModelType> = {
  analyze_text_file: MODEL_TYPES.LLM,
  analyze_image: MODEL_TYPES.VLM,
  analyze_audio: MODEL_TYPES.VLM4,
  analyze_video: MODEL_TYPES.VLM3,
};

type Field = ToolParam | SkillParam;

export function toolParamError(
  param: Field,
  value: unknown,
  t: (key: string, params?: Record<string, number>) => string
) {
  if (param.name === "init_path" && !String(value ?? "").trim())
    return t("toolConfig.validation.initPathEmpty");
  if (value == null || value === "") return;
  if (param.name === "server_url") {
    try {
      if (!["http:", "https:"].includes(new URL(String(value)).protocol))
        return t("knowledgeBase.error.invalidUrlProtocol");
    } catch {
      return t("knowledgeBase.error.invalidUrlFormat");
    }
  }
  if (param.type !== "number" || !param.constraints) return;
  const number = Number(value);
  const { ge, gt, le, lt } = param.constraints;
  if (!Number.isFinite(number))
    return t("toolConfig.validation.number.invalid");
  if (ge !== undefined && number < ge)
    return t("toolConfig.validation.number.min", { min: ge });
  if (gt !== undefined && number <= gt)
    return t("toolConfig.validation.number.gt", { value: gt });
  if (le !== undefined && number > le)
    return t("toolConfig.validation.number.max", { max: le });
  if (lt !== undefined && number >= lt)
    return t("toolConfig.validation.number.lt", { value: lt });
}

interface ControlProps {
  toolName?: string;
  param: Field;
  description?: string;
  rerank?: { modelName?: string; displayName?: string };
  spaces?: { id: string; name: string }[];
  loadingSpaces?: boolean;
  id?: string;
  value?: Field["value"];
  onChange?: (value: Field["value"]) => void;
}

function ModelSelector({
  modelType,
  id,
  value,
  onChange,
}: Pick<ControlProps, "id" | "value" | "onChange"> & { modelType: ModelType }) {
  const { t } = useTranslation("common");
  const { data: models = [], isFetching } = useQuery({
    queryKey: ["models", "registered", "toolConfig", modelType],
    queryFn: () => modelService.getAllModels(),
    staleTime: 60_000,
    gcTime: 5 * 60_000,
  });
  return (
    <Select
      id={id}
      className="w-full"
      placeholder={t("toolConfig.placeholder.useDefaultModel")}
      value={value == null || value === "" ? undefined : Number(value)}
      onChange={(next) => onChange?.(next ?? null)}
      options={models
        .filter((model) => model.type === modelType)
        .map((model) => ({
          value: model.id,
          label: model.displayName || model.name,
        }))}
      loading={isFetching}
      allowClear
      showSearch
      optionFilterProp="label"
      notFoundContent={
        isFetching ? undefined : t("toolConfig.placeholder.noAvailableModels")
      }
    />
  );
}

// Ant Form supplies value/onChange for Tool fields. Skill fields pass them directly.
export function ToolParamControl({
  toolName,
  param,
  description,
  rerank,
  spaces,
  loadingSpaces,
  id,
  value,
  onChange,
}: ControlProps) {
  const { t } = useTranslation("common");
  const name = description || param.name;
  const placeholder = t("toolConfig.input.string.placeholder", { name });
  const input = { id, className: "w-full", placeholder, value, onChange };
  const modelType = toolName && ANALYZE_TOOL_MODEL_TYPES[toolName];
  if (param.name === "selected_model_id" && modelType)
    return (
      <ModelSelector
        modelType={modelType}
        id={id}
        value={value}
        onChange={onChange}
      />
    );

  if (param.name === "knowledge_space_id" && spaces)
    return (
      <Select
        {...input}
        showSearch
        optionFilterProp="label"
        loading={loadingSpaces}
        options={spaces.map((space) => ({
          value: space.id,
          label: space.name,
        }))}
      />
    );

  if (param.name === "rerank_model_name" && rerank?.modelName)
    return (
      <Select
        {...input}
        allowClear
        onChange={(next) => onChange?.(next ?? null)}
        options={[
          {
            value: rerank.modelName,
            label: rerank.displayName || rerank.modelName,
          },
        ]}
      />
    );

  const options = toolName
    ? getToolParamOptions(toolName, param.name)
    : undefined;
  if (options?.length)
    return (
      <Select
        {...input}
        options={options.map((option) => ({
          value: option,
          label:
            param.name === "search_mode"
              ? t("agent.knowledge.searchMode." + option)
              : String(option),
        }))}
      />
    );

  if (param.type === "number") return <InputNumber {...input} />;
  if (param.type === "boolean")
    return (
      <ParamSwitch checked={!!value} onChange={(next) => onChange?.(next)} />
    );

  const text = {
    ...input,
    value: value == null ? "" : String(value),
    onChange: (
      event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>
    ) => onChange?.(event.target.value),
  };
  if (
    ("sensitive" in param && param.sensitive) ||
    /password|authorization|api[_-]?key|secret|token/i.test(param.name)
  )
    return (
      <Input.Password
        {...text}
        autoComplete="new-password"
        placeholder={
          param.configured ? t("toolConfig.input.savedCredential") : placeholder
        }
      />
    );

  return (
    <Input.TextArea
      {...text}
      autoSize={{
        minRows: 1,
        maxRows: param.name === "rerank_model_name" ? 2 : 8,
      }}
      placeholder={t("toolConfig.input." + param.type + ".placeholder", {
        name,
      })}
      style={{ resize: "vertical" }}
    />
  );
}
