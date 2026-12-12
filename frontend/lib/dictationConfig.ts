// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { STTModelConfig } from "@/types/modelConfig";

export function isDictationConfigured(config?: STTModelConfig): boolean {
  if (!config?.modelName) return false;
  return config.modelFactory === "volcengine"
    ? Boolean(
        config.modelAppid &&
        (config.hasAccessToken ?? Boolean(config.accessToken))
      )
    : (config.apiConfig?.hasApiKey ?? Boolean(config.apiConfig?.apiKey));
}

export function buildDictationConfig(
  config?: STTModelConfig
): Record<string, string> {
  // Presence flags identify a server-managed default. Never send placeholder credentials.
  if (
    config?.apiConfig?.hasApiKey !== undefined ||
    config?.hasAccessToken !== undefined
  ) {
    return { language: "zh" };
  }
  if (config?.modelFactory === "volcengine") {
    return {
      language: "zh",
      model: config.modelName || "",
      model_factory: "volcengine",
      model_appid: config.modelAppid || "",
      access_token: config.accessToken || "",
      base_url:
        config.apiConfig?.modelUrl ||
        "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel",
    };
  }
  return {
    language: "zh",
    api_key: config?.apiConfig?.apiKey || "sk-no-api-key",
    model: config?.modelName || "qwen3-asr-flash-realtime",
    base_url: config?.apiConfig?.modelUrl || "",
  };
}

/**
 * Whether the configured TTS model allows reply read-aloud playback.
 */
export function isReadAloudConfigured(config?: STTModelConfig): boolean {
  return Boolean(config?.modelName?.trim());
}
