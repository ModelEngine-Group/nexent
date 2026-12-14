// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import assert from "node:assert/strict";
import test from "node:test";

import { buildPublicFrontendConfig } from "../base-path.mjs";

test("exposes the conversation share address even when a backend northbound URL is set", () => {
  assert.deepEqual(
    buildPublicFrontendConfig({
      SHARE_BASE_URL: "https://share.example.com",
      NORTHBOUND_EXTERNAL_URL: "https://api.example.com/root/",
      AGENT_SHARE_TOKEN_SECRET: "must-not-leak",
    }),
    {
      shareBaseUrl: "https://share.example.com",
    }
  );
});

test("uses an empty share address by default", () => {
  assert.deepEqual(buildPublicFrontendConfig({}), { shareBaseUrl: "" });
});
