// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { agentParameterValues } from "@/lib/modelParameterLayers";
import type {
  Agent,
  ModelParamsOverrideEntry,
  PublishedAgent,
} from "@/types/agentConfig";
import type {
  ModelOption as CatalogModelOption,
  ReasoningEffort,
} from "@/types/modelConfig";
import type { ModelOption as SelectorModelOption } from "@/app/newchat/ui/model-selector";
import { DEFAULT_REASONING_EFFORT } from "@/const/modelConfig";
import { isReasoningEffort } from "@/lib/modelReasoning";

export type ModelSelectionScope = "agent" | "tenant";

const samplingDefaults = (
  model: CatalogModelOption | undefined,
  sampling: ModelParamsOverrideEntry | undefined
): Pick<SelectorModelOption, "defaultSampling"> => {
  // Fall back per field. A zero set by the Agent is a valid override.
  const temperature =
    sampling?.temperature ??
    model?.temperature ??
    model?.effectiveSampling?.temperature;
  const topP =
    sampling?.top_p ?? model?.topP ?? model?.effectiveSampling?.top_p;
  const defaults = {
    ...(temperature != null ? { temperature } : {}),
    ...(topP != null ? { top_p: topP } : {}),
  };
  return Object.keys(defaults).length ? { defaultSampling: defaults } : {};
};

const reasoningDefaults = (
  model: CatalogModelOption | undefined,
  extra: ModelParamsOverrideEntry["extra_params"]
): Partial<SelectorModelOption> => {
  const capability = model?.reasoningCapability;
  const defaults = {
    reasoningCapability: capability,
    defaultDeepThinking:
      typeof extra?.enable_thinking === "boolean"
        ? extra.enable_thinking
        : (model?.enableThinking ?? false),
  };
  if (capability?.status !== "supported") return defaults;

  // Token budgets and effort levels are alternative controls for the same capability.
  const budget = capability.controls?.find(
    (control) => control.type === "budget_tokens"
  );
  if (budget?.type === "budget_tokens") {
    const agentBudget = extra?.reasoning_budget_tokens;
    const modelBudget = model?.extraParams?.reasoning_budget_tokens;
    return {
      ...defaults,
      budgetTokens: { min: budget.min, max: budget.max },
      defaultBudgetTokens:
        typeof agentBudget === "number"
          ? agentBudget
          : typeof modelBudget === "number"
            ? modelBudget
            : undefined,
    };
  }

  const effort = capability.controls?.find(
    (control) => control.type === "effort"
  );
  const levels = (
    effort?.type === "effort" ? effort.values : capability.levels
  ).filter(isReasoningEffort);
  if (!levels.length) return defaults;

  const effortLevels: ReasoningEffort[] = [
    "auto",
    ...levels.filter((level) => level !== "auto"),
  ];
  const defaultEffort = [
    extra?.reasoning_effort,
    model?.defaultReasoningEffort,
    DEFAULT_REASONING_EFFORT,
  ].find(
    (candidate): candidate is ReasoningEffort =>
      isReasoningEffort(candidate) && effortLevels.includes(candidate)
  );
  return {
    ...defaults,
    efforts: effortLevels.map((level) => ({ id: level, name: level })),
    defaultEffort,
  };
};

const toSelectorModel = (
  id: string,
  name: string,
  model: CatalogModelOption | undefined,
  sampling:
    NonNullable<PublishedAgent["model_params_override"]>[string] | undefined
): SelectorModelOption => {
  const identity = { id, name, connectStatus: model?.connect_status };
  if (model?.profileSchemaVersion) {
    return {
      ...identity,
      profileSchemaVersion: model.profileSchemaVersion,
      agentParameterDefaults: sampling
        ? agentParameterValues({ ...sampling })
        : {},
    };
  }
  return {
    ...reasoningDefaults(model, sampling?.extra_params),
    ...identity,
    ...samplingDefaults(model, sampling),
  };
};

const configuredModelOptions = (
  agent: PublishedAgent,
  catalog: readonly CatalogModelOption[]
): ReadonlyArray<{ id: string; name: string }> => {
  const { model_ids, model_names } = agent;
  if (model_ids?.length && model_names?.length) {
    const llmIds = new Set(
      catalog
        .filter((model) => model.type === "llm")
        .map((model) => String(model.id))
    );
    return model_ids
      .map((id, index) => ({
        id: String(id),
        name: model_names[index] || `Model ${id}`,
      }))
      .filter(({ id }) => llmIds.has(id));
  }

  const legacy = agent as PublishedAgent & {
    model_name?: string;
    model?: string;
  };
  for (const name of [legacy.model_name, legacy.model]) {
    const matches = (item: CatalogModelOption) =>
      item.displayName === name || item.name === name;
    if (name && catalog.some((item) => item.type === "llm" && matches(item))) {
      return [{ id: String(catalog.find(matches)?.id ?? name), name }];
    }
  }
  return [];
};

function indexModelAliases(catalog: readonly CatalogModelOption[]) {
  const aliases = new Map<string, CatalogModelOption>();
  for (const model of catalog) {
    for (const alias of [String(model.id), model.name, model.displayName]) {
      // Match the original catalog order even if names and IDs overlap.
      if (alias != null && !aliases.has(alias)) aliases.set(alias, model);
    }
  }
  return aliases;
}

export const deriveModelOptions = (
  agent: Agent | PublishedAgent,
  availableModels: readonly CatalogModelOption[],
  scope: ModelSelectionScope = "agent"
): readonly SelectorModelOption[] => {
  const typedAgent = agent as PublishedAgent;
  const candidates =
    scope === "tenant"
      ? availableModels
          .filter((model) => model.type === "llm")
          .map((model) => ({
            id: String(model.id),
            name: model.displayName || model.name,
          }))
      : configuredModelOptions(typedAgent, availableModels);
  const aliases = indexModelAliases(availableModels);
  return candidates.map(({ id, name }) => {
    const model = aliases.get(id);
    const sampling =
      scope === "agent" ? typedAgent.model_params_override?.[id] : undefined;
    return toSelectorModel(id, name, model, sampling);
  });
};
