// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import assert from "node:assert/strict";
import test from "node:test";
import {
  isDictationConfigured,
  buildDictationConfig,
} from "../lib/dictationConfig.ts";

test("saved API-key configuration remains available after redaction", () => {
  assert.equal(
    isDictationConfigured({
      modelName: "asr",
      displayName: "ASR",
      apiConfig: { apiKey: "", hasApiKey: true, modelUrl: "url" },
    }),
    true
  );
});
test("saved Volcano token remains available after redaction", () => {
  assert.equal(
    isDictationConfigured({
      modelName: "asr",
      displayName: "ASR",
      modelFactory: "volcengine",
      modelAppid: "app",
      accessToken: "",
      hasAccessToken: true,
      apiConfig: { apiKey: "", modelUrl: "url" },
    }),
    true
  );
});
test("explicit missing credentials remain unavailable", () => {
  assert.equal(
    isDictationConfigured({
      modelName: "asr",
      displayName: "ASR",
      apiConfig: { apiKey: "legacy", hasApiKey: false, modelUrl: "url" },
    }),
    false
  );
  assert.equal(isDictationConfigured(undefined), false);
});

test("redacted saved models send only language so Runtime resolves tenant credentials", () => {
  for (const config of [
    {
      modelName: "asr",
      apiConfig: { apiKey: "", hasApiKey: true, modelUrl: "url" },
    },
    {
      modelName: "asr",
      modelFactory: "volcengine",
      modelAppid: "app",
      accessToken: "",
      hasAccessToken: true,
    },
  ])
    assert.deepEqual(buildDictationConfig(config), { language: "zh" });
});
test("legacy explicit credentials remain supported", () => {
  assert.equal(
    buildDictationConfig({
      modelName: "asr",
      apiConfig: { apiKey: "test-key", modelUrl: "url" },
    }).api_key,
    "test-key"
  );
  assert.equal(
    buildDictationConfig({
      modelName: "asr",
      modelFactory: "volcengine",
      accessToken: "test-token",
    }).access_token,
    "test-token"
  );
});
test("missing model or Volcano app ID remains unavailable", () => {
  assert.equal(
    isDictationConfigured({ apiConfig: { hasApiKey: true } }),
    false
  );
  assert.equal(
    isDictationConfigured({
      modelName: "asr",
      modelFactory: "volcengine",
      hasAccessToken: true,
    }),
    false
  );
  assert.equal(
    isDictationConfigured({
      modelName: "asr",
      modelFactory: "volcengine",
      modelAppid: "app",
      hasAccessToken: false,
      accessToken: "legacy",
    }),
    false
  );
});
