// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import assert from "node:assert/strict";
import test from "node:test";
import {
  readModelConfigCache,
  sanitizeModelConfigs,
} from "../lib/configCredentials.ts";

function storageWith(raw) {
  const values = new Map([
    ["model", raw],
    ["app", "unrelated-app-settings"],
  ]);
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key),
  };
}

test("legacy model secrets are removed from storage and restored display state", () => {
  const storage = storageWith(
    JSON.stringify({
      llm: {
        id: 7,
        modelName: "model",
        displayName: "Display",
        contextWindowTokens: 4096,
        apiConfig: {
          apiKey: "legacy-api-secret",
          modelUrl: "https://model.invalid",
        },
      },
      stt: {
        modelName: "voice",
        displayName: "Voice",
        accessToken: "legacy-token-secret",
        modelFactory: "factory",
        modelAppid: "app-id",
        apiConfig: { apiKey: "", modelUrl: "" },
      },
    })
  );
  const restored = readModelConfigCache(storage);
  const wire = JSON.stringify(restored) + storage.getItem("model");
  assert.ok(!wire.includes("legacy-api-secret"));
  assert.ok(!wire.includes("legacy-token-secret"));
  assert.equal(restored.llm.id, 7);
  assert.equal(restored.llm.contextWindowTokens, 4096);
  assert.equal(restored.llm.apiConfig.hasApiKey, true);
  assert.equal(restored.stt.hasAccessToken, true);
  assert.equal(restored.stt.modelAppid, "app-id");
  assert.equal(storage.getItem("app"), "unrelated-app-settings");
});

test("sanitization does not mutate a credential replacement draft", () => {
  const original = {
    stt: {
      modelName: "voice",
      displayName: "Voice",
      accessToken: "new-token-secret",
      apiConfig: { apiKey: "new-api-secret", modelUrl: "url" },
    },
  };
  const result = sanitizeModelConfigs(original);
  assert.equal(result.stt.apiConfig.apiKey, "");
  assert.equal(result.stt.accessToken, "");
  assert.equal(original.stt.apiConfig.apiKey, "new-api-secret");
  assert.equal(original.stt.accessToken, "new-token-secret");
});

test("corrupt legacy cache is deleted without exposing its contents in errors", () => {
  const storage = storageWith('{"apiKey":"legacy-secret",');
  assert.throws(
    () => readModelConfigCache(storage),
    (error) => {
      assert.ok(!error.message.includes("legacy-secret"));
      return true;
    }
  );
  assert.equal(storage.getItem("model"), null);
  assert.equal(storage.getItem("app"), "unrelated-app-settings");
});

test("a failed rewrite cannot retain the original secret cache", () => {
  const storage = storageWith(
    JSON.stringify({
      llm: {
        modelName: "model",
        displayName: "Model",
        apiConfig: { apiKey: "old-secret", modelUrl: "url" },
      },
    })
  );
  storage.setItem = () => {
    throw new Error("Storage quota exceeded");
  };
  assert.throws(() => readModelConfigCache(storage));
  assert.equal(storage.getItem("model"), null);
});

test("empty cache and explicitly absent credentials stay absent", () => {
  assert.equal(readModelConfigCache(storageWith(null)), null);
  const result = sanitizeModelConfigs({
    llm: {
      modelName: "model",
      displayName: "Model",
      apiConfig: { apiKey: "", hasApiKey: false, modelUrl: "url" },
    },
  });
  assert.equal(result.llm.apiConfig.hasApiKey, false);
});

test("legacy credential aliases and authentication headers are not persisted", () => {
  const result = sanitizeModelConfigs({
    llm: {
      modelName: "model",
      displayName: "Model",
      api_key: "alias-api-secret",
      access_token: "alias-token-secret",
      http_headers: { Authorization: "header-secret" },
      credentials: { key: "nested-secret" },
      apiConfig: {
        apiKey: "",
        modelUrl: "url",
        headers: { Authorization: "header-secret" },
      },
    },
  });
  assert.doesNotMatch(
    JSON.stringify(result),
    /alias-api-secret|alias-token-secret|header-secret|nested-secret/
  );
});

test("already sanitized cache is not rewritten on repeated renders", () => {
  const models = sanitizeModelConfigs({
    llm: {
      modelName: "model",
      displayName: "Model",
      apiConfig: { apiKey: "", modelUrl: "url" },
    },
  });
  const storage = storageWith(JSON.stringify(models));
  storage.removeItem = () => assert.fail("Safe cache must not be deleted");
  storage.setItem = () => assert.fail("Safe cache must not be rewritten");
  assert.deepEqual(readModelConfigCache(storage), models);
  assert.deepEqual(readModelConfigCache(storage), models);
});
