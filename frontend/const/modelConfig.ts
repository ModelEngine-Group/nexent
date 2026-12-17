// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { publicAsset } from "@/lib/publicAsset";

export const APP_DISPLAY_NAME = "Nexent";
// Model type constants
export const MODEL_TYPES = {
  LLM: "llm",
  EMBEDDING: "embedding",
  MULTI_EMBEDDING: "multi_embedding",
  RERANK: "rerank",
  STT: "stt",
  TTS: "tts",
  VLM: "vlm",
  VLM2: "vlm2",
  VLM3: "vlm3",
  VLM4: "vlm4",
} as const;

// Model source constants
export const MODEL_SOURCES = {
  OPENAI: "openai",
  SILICON: "silicon",
  MODELENGINE: "modelengine",
  OPENAI_API_COMPATIBLE: "OpenAI-API-Compatible",
  CUSTOM: "custom",
  DASHSCOPE: "dashscope",
  TOKENPONY: "tokenpony",
  VOLCENGINE: "volcengine",
  DEEPSEEK: "deepseek",
  ZHIPU: "zhipu",
  ANTHROPIC: "anthropic",
  GOOGLE: "google",
  MISTRAL: "mistral",
  XAI: "xai",
} as const;

// Providers exposed by the "Import from provider" flow.
export const MODEL_IMPORT_PROVIDER_KEYS: readonly string[] = [
  "silicon",
  "dashscope",
  "tokenpony",
  "openai",
  "volcengine",
  "modelengine",
  "deepseek",
];

// Model status constants
export const MODEL_STATUS = {
  AVAILABLE: "available",
  UNAVAILABLE: "unavailable",
  CHECKING: "detecting",
  UNCHECKED: "not_detected",
} as const;

export const DEFAULT_REASONING_EFFORT = "auto" as const;

export const REASONING_EFFORT_VALUES = [
  "auto",
  "none",
  "minimal",
  "low",
  "medium",
  "high",
  "xhigh",
  "max",
] as const;

// Icon type constants
export const ICON_TYPES = {
  PRESET: "preset",
  CUSTOM: "custom",
} as const;

// Provider detection and icon mapping
export const MODEL_PROVIDER_KEYS = [
  "modelengine",
  "qwen",
  "openai",
  "siliconflow",
  "jina",
  "deepseek",
  "aliyuncs",
  "tokenpony",
  "dashscope",
  "volcengine",
  "zhipu",
  "anthropic",
  "google",
  "mistral",
  "xai",
] as const;

export type ModelProviderKey = (typeof MODEL_PROVIDER_KEYS)[number];

// Direct provider hint string mapping (no arrays)
export const PROVIDER_HINTS: Record<ModelProviderKey, string> = {
  modelengine: "open/router",
  qwen: "qwen",
  openai: "openai",
  siliconflow: "siliconflow",
  jina: "jina",
  deepseek: "deepseek",
  aliyuncs: "aliyuncs",
  tokenpony: "tokenpony",
  dashscope: "dashscope",
  volcengine: "bytedance",
  zhipu: "bigmodel.cn",
  anthropic: "anthropic",
  google: "generativelanguage.googleapis.com",
  mistral: "mistral.ai",
  xai: "api.x.ai",
};

// Icon filenames for providers
export const PROVIDER_ICON_MAP: Record<ModelProviderKey, string> = {
  modelengine: publicAsset("/modelengine-logo.png"),
  qwen: publicAsset("/qwen.png"),
  openai: publicAsset("/openai.png"),
  siliconflow: publicAsset("/siliconflow.png"),
  jina: publicAsset("/jina.png"),
  deepseek: publicAsset("/deepseek.png"),
  aliyuncs: publicAsset("/aliyuncs.png"),
  dashscope: publicAsset("/aliyuncs.png"),
  tokenpony: publicAsset("/tokenpony.png"),
  volcengine: publicAsset("/volcengine.png"),
  zhipu: publicAsset("/default-icon.png"),
  anthropic: publicAsset("/default-icon.png"),
  google: publicAsset("/default-icon.png"),
  mistral: publicAsset("/default-icon.png"),
  xai: publicAsset("/default-icon.png"),
};

export const OFFICIAL_PROVIDER_ICON = publicAsset("/modelengine-logo.png");
export const DEFAULT_PROVIDER_ICON = publicAsset("/default-icon.png");

// Provider logo filenames for the agent model selection UI. Keys match the
// lowercased modelFactory/source of a model; entries without a logo fall back
// to an icon in the component.
export const MODEL_PROVIDER_LOGOS: Record<string, string> = {
  deepseek: "/deepseek.png",
  openai: "/openai.png",
  qwen: "/qwen.png",
  silicon: "/siliconflow.png",
  siliconflow: "/siliconflow.png",
  modelengine: "/modelengine.png",
};

// User role constants
export const USER_ROLES = {
  OPS: "OPS",
  SU: "SU",
  ADMIN: "ADMIN",
  DEV: "DEV",
  USER: "USER",
  ASSET_OWNER: "ASSET_OWNER",
} as const;

// Memory tab key constants
export const MEMORY_TAB_KEYS = {
  BASE: "base",
  TENANT: "tenant",
  AGENT_SHARED: "agentShared",
  USER_PERSONAL: "userPersonal",
  USER_AGENT: "userAgent",
} as const;

// Layout configuration constants
export const LAYOUT_CONFIG = {
  CARD_HEADER_PADDING: "10px 24px",
  CARD_BODY_PADDING: "12px 20px",
  MODEL_TITLE_MARGIN_LEFT: "0px",
  HEADER_HEIGHT: 57, // Card title height
  BUTTON_AREA_HEIGHT: 48, // Button area height
  CARD_GAP: 12, // Row gutter
  // App config specific
  APP_CARD_BODY_PADDING: "8px 20px",
};

// Card theme constants
export const CARD_THEMES = {
  default: {
    borderColor: "#e6e6e6",
    backgroundColor: "#ffffff",
  },
  llm: {
    borderColor: "#e6e6e6",
    backgroundColor: "#ffffff",
  },
  embedding: {
    borderColor: "#e6e6e6",
    backgroundColor: "#ffffff",
  },
  reranker: {
    borderColor: "#e6e6e6",
    backgroundColor: "#ffffff",
  },
  multimodal: {
    borderColor: "#e6e6e6",
    backgroundColor: "#ffffff",
  },
  voice: {
    borderColor: "#e6e6e6",
    backgroundColor: "#ffffff",
  },
};
