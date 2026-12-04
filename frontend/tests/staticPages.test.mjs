// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { nginxAccessMap } from "../scripts/nginx-access-paths.mjs";
import {
  collectPages,
  nginxMaps,
  pagePatterns,
  requestLocale,
} from "../scripts/static-pages.mjs";

const pages = collectPages(fileURLToPath(new URL("../", import.meta.url)));

test("the frontend build accepts only root or absolute paths with literal segments", () => {
  for (const [basePath, expected] of [
    ["/", ""],
    ["", ""],
    ["  /team_1/web-v2~x  ", "/team_1/web-v2~x"],
    ["/nexent.v2", null],
    ["/nexent//v2", null],
    ["/nexent/", null],
    ["nexent", null],
  ]) {
    const result = spawnSync(
      process.execPath,
      [
        "--input-type=module",
        "-e",
        "import { BASE_PATH } from './base-path.mjs'; process.stdout.write(BASE_PATH);",
      ],
      {
        cwd: new URL("../", import.meta.url),
        env: { ...process.env, NEXT_PUBLIC_BASE_PATH: basePath },
        encoding: "utf8",
      }
    );
    assert.ifError(result.error);
    if (expected === null) {
      assert.equal(result.status, 1, basePath);
      assert.match(result.stderr, /basePath must be/);
    } else {
      assert.equal(result.status, 0, result.stderr);
      assert.equal(result.stdout, expected);
    }
  }
});

test("the browser reads the deployment prefix from the HTML base element", () => {
  for (const prefix of ["", "/team_1/web-v2~x"]) {
    const result = spawnSync(
      process.execPath,
      [
        "--input-type=module",
        "-e",
        `globalThis.document = {
          querySelector: () => ({ getAttribute: () => ${JSON.stringify(prefix + "/")} })
        };
        const { BASE_PATH } = await import("./base-path.mjs");
        process.stdout.write(BASE_PATH);`,
      ],
      {
        cwd: new URL("../", import.meta.url),
        env: { ...process.env, NEXT_PUBLIC_BASE_PATH: "/ignored" },
        encoding: "utf8",
      }
    );
    assert.ifError(result.error);
    assert.equal(result.status, 0, result.stderr);
    assert.equal(result.stdout, prefix);
  }
});

test("development and Nginx share the complete page inventory", () => {
  assert.equal(pages.length, 30);
  assert.deepEqual(
    pages.filter(({ route }) => route.includes(":")).map(({ route }) => route),
    ["agents/:agentId", "evaluation/:id", "share/:shareId"]
  );
  for (const base of ["", "/nexent", "/a.b"]) {
    const patterns = pagePatterns(pages, base);
    const localized = new RegExp(patterns.localized);
    const unlocalized = new RegExp(patterns.unlocalized);
    for (const { route } of pages) {
      const url = "/" + route.replace(/:\w+/, "new-id");
      assert.ok(unlocalized.test(base + url));
      for (const locale of ["zh", "en"])
        assert.ok(localized.test(base + "/" + locale + url));
    }
    for (const path of [
      "/unknown",
      "/api",
      "/modelengine-logo.png",
      "/share/deleted.js",
    ]) {
      assert.ok(!unlocalized.test(base + path));
      assert.ok(!localized.test(base + "/en" + path));
    }
    assert.ok(!localized.test("/axb/en/newchat"));
  }
  const maps = nginxMaps(pages);
  assert.ok(maps.includes("$nexent_unlocalized_page"));
  assert.ok(maps.includes("    ~^/(?:zh|en)"));
  assert.ok(!maps.includes("    ~^/nexent/"));
});

test("locale selection prioritizes a complete cookie value and the first language", () => {
  assert.equal(requestLocale("foo=en; NEXT_LOCALE=zh", "en"), "zh");
  assert.equal(requestLocale("NEXT_LOCALE=invalid", "en-GB,zh"), "en");
  assert.equal(requestLocale("XXXNEXT_LOCALE=en", "ja,en"), "zh");
  assert.equal(requestLocale(undefined, undefined), "zh");
});

test("access logs redact dynamic route parameters and preserve other paths", () => {
  const map = nginxAccessMap(pages, [
    { path: "/api/conversation/{id}" },
    { path: "/api/conversation/list" },
    { path: "/api/file/download/{object_name:path}" },
    { path: "/api/skill/{id:int}" },
    { path: "/api/configuration/a-very-long-public-operation-name" },
  ]);
  assert.ok(map.includes("default $nexent_log_original_path;"));
  assert.ok(
    map.includes('"~^(?<log_original_path>[^?]+)" $log_original_path;')
  );
  assert.ok(
    map.includes('"/api/conversation/list" $nexent_log_original_path;')
  );
  assert.ok(
    map.includes('"~^/api/conversation/[^/]+$" "/api/conversation/{id}";')
  );
  assert.ok(
    map.includes(
      '"~^/api/file/download/.*$" "/api/file/download/{object_name}";'
    )
  );
  assert.ok(map.includes('"~^/api/skill/[0-9]+$" "/api/skill/{id}";'));
  assert.ok(map.includes('"~^/en/share/[^/]+$" "/en/share/{shareId}";'));
  assert.ok(
    map.includes(
      '"/api/configuration/a-very-long-public-operation-name" $nexent_log_original_path;'
    )
  );
  assert.ok(
    map.includes('"~^/nexent/attachments/.*$" "/nexent/attachments/{object}";')
  );
  assert.ok(!map.includes("/assets/"));
  assert.ok(!map.includes("$request_uri"));
  assert.throws(
    () => nginxAccessMap([], [{ path: "/api/$unsafe" }]),
    /Invalid access log route/
  );
});
