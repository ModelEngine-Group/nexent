// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ModelConfig, STTModelConfig } from "../types/modelConfig";

/** Keep shared display state free of credentials, including legacy responses. */
export function sanitizeModelConfigs<T extends Partial<ModelConfig>>(
  models: T
): T {
  if (!models || typeof models !== "object" || Array.isArray(models)) {
    throw new Error("Invalid cached model configuration");
  }
  return Object.fromEntries(
    Object.entries(models).map(([key, model]) => {
      const voice = model as STTModelConfig;
      const display: Record<string, unknown> = { ...model };
      for (const field of [
        "api_key",
        "access_token",
        "http_headers",
        "headers",
        "credentials",
      ]) {
        delete display[field];
      }
      return [
        key,
        {
          ...display,
          apiConfig: {
            modelUrl: model.apiConfig?.modelUrl ?? "",
            apiKey: "",
            hasApiKey:
              model.apiConfig?.hasApiKey ?? Boolean(model.apiConfig?.apiKey),
          },
          ...("accessToken" in model
            ? {
                accessToken: "",
                hasAccessToken:
                  voice.hasAccessToken ?? Boolean(voice.accessToken),
              }
            : {}),
        },
      ];
    })
  ) as T;
}

/** Remove unsafe legacy entries before rewriting; leave already-safe caches alone. */
export function readModelConfigCache(
  storage: Pick<Storage, "getItem" | "setItem" | "removeItem">
): Partial<ModelConfig> | null {
  const raw = storage.getItem("model");
  if (raw === null) return null;
  let sanitized: Partial<ModelConfig>;
  try {
    sanitized = sanitizeModelConfigs(JSON.parse(raw) as Partial<ModelConfig>);
  } catch {
    storage.removeItem("model");
    throw new Error("Invalid cached model configuration");
  }
  const serialized = JSON.stringify(sanitized);
  if (serialized !== raw) {
    storage.removeItem("model");
    storage.setItem("model", serialized);
  }
  return sanitized;
}
