// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const require = createRequire(fileURLToPath(new URL("../../../frontend/package.json", import.meta.url)));
const { chromium } = require("@playwright/test");
let input = "";
for await (const chunk of process.stdin) input += chunk;
const profile = JSON.parse(input);
const browser = await chromium.launch();
try {
  const context = await browser.newContext({ ignoreHTTPSErrors: profile.trustFixtureTLS });
  try {
    await context.addCookies(profile.cookies);
    const page = await context.newPage();
    for (const { route, marker } of profile.pages) {
      const url = profile.entry + "/en/" + route + "?from=d3";
      await page.goto(url);
      await page.getByText(marker, { exact: false }).first().waitFor();
      assert.equal(page.url(), url);
      await page.reload();
      await page.getByText(marker, { exact: false }).first().waitFor();
      assert.equal(page.url(), url);
    }
    for (const [legacy, target] of [["agent-repository", "agent-space"], ["aidp-knowledges", "knowledges"]]) {
      await page.goto(profile.entry + "/zh/" + legacy);
      await page.waitForURL(profile.entry + "/zh/" + target);
    }
  } finally { await context.close(); }
} finally { await browser.close(); }
