// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ModelOption } from "@/app/newchat/ui/model-selector";

export function getVersionModelChoices(
  catalog: ReadonlyMap<string, ModelOption>,
  modelIds: readonly number[] = [],
  preferredId?: string
) {
  const versionModels = modelIds
    .map((id) => catalog.get(String(id)))
    .filter((model): model is ModelOption => model !== undefined);
  return {
    versionModels,
    modelId:
      versionModels.find(({ id }) => id === preferredId)?.id ??
      versionModels[0]?.id,
  };
}
