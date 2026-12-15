// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import path from "node:path";
import { defineConfig } from "vitest/config";
import { spaTestAliases } from "./spa/aliases.mjs";

export default defineConfig({
  oxc: {
    jsx: { runtime: "automatic" },
  },
  resolve: {
    alias: [
      ...spaTestAliases,
      {
        find: "@/app/i18n",
        replacement: path.resolve(__dirname, "tests/component/i18nStub.ts"),
      },
      {
        find: "@/app",
        replacement: path.resolve(__dirname, "app/[locale]"),
      },
      { find: "@", replacement: path.resolve(__dirname) },
    ],
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./tests/component/setup.ts"],
    include: ["tests/component/**/*.test.tsx"],
    clearMocks: true,
    // Component specs render the whole antd agent workspace and mirror the D1
    // harness (test/automation/d1/agent-config.vitest.config.mjs), which also
    // allows 30s per test; the 5s default is too tight for a full page render.
    testTimeout: 30_000,
  },
});
