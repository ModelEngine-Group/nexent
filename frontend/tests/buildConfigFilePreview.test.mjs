// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const BUILD_CONFIG = fileURLToPath(
  new URL("../build-config.js", import.meta.url)
);

function runBuildConfig(t, environment) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "nexent-preview-switch-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  // The switch must survive a restart next to keys the deployer already set.
  for (const locale of ["zh", "en"]) {
    fs.mkdirSync(path.join(root, "locales", locale), { recursive: true });
    fs.writeFileSync(
      path.join(root, "locales", locale, "custom.json"),
      JSON.stringify({ productName: "Kept name" }),
      "utf8"
    );
  }
  const env = { ...process.env, PROJECT_CONFIG_DIR: root };
  delete env.DISABLE_FILE_PREVIEW;
  if (environment !== undefined) {
    env.DISABLE_FILE_PREVIEW = environment;
  }
  const result = spawnSync(process.execPath, [BUILD_CONFIG], { env });
  assert.equal(result.status, 0, String(result.stderr));
  return Object.fromEntries(
    ["zh", "en"].map((locale) => [
      locale,
      JSON.parse(
        fs.readFileSync(
          path.join(root, "locales", locale, "custom.json"),
          "utf8"
        )
      ),
    ])
  );
}

for (const [label, environment, expected] of [
  ["true", "true", true],
  ["an uppercase value", "TRUE", true],
  ["false", "false", false],
  ["an unsupported value", "1", false],
]) {
  test(`startup writes ${expected} when DISABLE_FILE_PREVIEW is ${label}`, (t) => {
    const generated = runBuildConfig(t, environment);
    for (const locale of ["zh", "en"]) {
      assert.equal(generated[locale].DISABLE_FILE_PREVIEW, expected);
      assert.equal(generated[locale].productName, "Kept name");
    }
  });
}

test("startup writes false when DISABLE_FILE_PREVIEW is unset", (t) => {
  const generated = runBuildConfig(t, undefined);
  for (const locale of ["zh", "en"]) {
    assert.equal(generated[locale].DISABLE_FILE_PREVIEW, false);
  }
});
