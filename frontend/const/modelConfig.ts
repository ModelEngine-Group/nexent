// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { publicAsset } from "@/lib/publicAsset";

export const APP_DISPLAY_NAME = "Nexent";
export const APP_DISPLAY_DESCRIPTION =
  "Nexent 是一个开源智能体平台，基于 MCP 工具生态系统，提供灵活的多模态问答、检索、数据分析、处理等能力。";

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
  ATLASCLOUD: "atlascloud",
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
  "atlascloud",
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
  "atlascloud",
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
  atlascloud: "atlascloud",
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
  atlascloud: publicAsset("/default-icon.png"),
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

// Provider official website links
export const PROVIDER_LINKS: Record<string, string> = {
  modelengine: "https://modelengine-ai.net/",
  siliconflow: "https://siliconflow.ai/",
  openai: "https://platform.openai.com/",
  kimi: "https://platform.moonshot.ai/",
  deepseek: "https://platform.deepseek.com/",
  qwen: "https://bailian.console.aliyun.com/",
  jina: "https://jina.ai/",
  baai: "https://www.baai.ac.cn/",
  dashscope: "https://dashscope.aliyun.com/",
  tokenpony: "https://www.tokenpony.cn/",
  volcengine: "https://www.volcengine.com/",
  zhipu: "https://open.bigmodel.cn/",
  anthropic: "https://www.anthropic.com/",
  google: "https://ai.google.dev/gemini-api/docs/openai",
  mistral: "https://docs.mistral.ai/",
  xai: "https://docs.x.ai/",
  atlascloud: "https://www.atlascloud.ai/?utm_source=github&utm_medium=link&utm_campaign=nexent",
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

// Type for memory tab keys
export type MemoryTabKey =
  (typeof MEMORY_TAB_KEYS)[keyof typeof MEMORY_TAB_KEYS];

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
