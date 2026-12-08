// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { describe, expect, it } from "vitest";
import {
  isDictationConfigured,
  isReadAloudConfigured,
} from "@/lib/dictationConfig";
import type { STTModelConfig } from "@/types/modelConfig";

const model = (overrides: Partial<STTModelConfig> = {}): STTModelConfig => ({
  modelName: "voice-model",
  displayName: "Voice",
  apiConfig: { apiKey: "key", modelUrl: "https://example.invalid" },
  modelFactory: "dashscope",
  ...overrides,
});

describe("isDictationConfigured", () => {
  it("returns false without a model or model name", () => {
    expect(isDictationConfigured(undefined)).toBe(false);
    expect(isDictationConfigured(model({ modelName: "" }))).toBe(false);
  });

  it("requires an API key for non-volcengine factories", () => {
    expect(isDictationConfigured(model())).toBe(true);
    expect(
      isDictationConfigured(model({ apiConfig: { apiKey: "", modelUrl: "" } }))
    ).toBe(false);
  });

  it("requires both app ID and access token for volcengine", () => {
    expect(
      isDictationConfigured(
        model({
          modelFactory: "volcengine",
          modelAppid: "app",
          accessToken: "token",
        })
      )
    ).toBe(true);
    expect(
      isDictationConfigured(
        model({
          modelFactory: "volcengine",
          modelAppid: "app",
          accessToken: "",
        })
      )
    ).toBe(false);
    expect(
      isDictationConfigured(
        model({
          modelFactory: "volcengine",
          modelAppid: "",
          accessToken: "token",
        })
      )
    ).toBe(false);
  });
});

describe("isReadAloudConfigured", () => {
  it("returns false without a model or model name", () => {
    expect(isReadAloudConfigured(undefined)).toBe(false);
    expect(isReadAloudConfigured(model({ modelName: "" }))).toBe(false);
  });

  it("treats a whitespace-only model name as unconfigured", () => {
    expect(isReadAloudConfigured(model({ modelName: "   " }))).toBe(false);
  });

  it("returns true when a TTS model name is set", () => {
    expect(isReadAloudConfigured(model())).toBe(true);
  });
});
