// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import assert from "node:assert/strict";
import test from "node:test";
import { createViteProxy } from "../scripts/vite-proxy.mjs";

const gateway = "http://gateway.test:5013";
const minio = "http://minio.test:9000";

for (const base of ["", "/team/web"]) {
  const proxy = createViteProxy(base, gateway, minio);
  const ruleFor = (url) =>
    Object.entries(proxy).find(([pattern]) =>
      new RegExp(pattern).test(url)
    )?.[1];

  test(`Vite routes browser APIs through the Gateway under ${base || "/"}`, () => {
    for (const path of [
      "/api/user/signin",
      "/api/user/password",
      "/api/user/refresh_token",
      "/api/file/storage/",
      "/api/file/storage/batch-urls",
      "/api/file/download/attachments/owner/report.txt",
      "/api/file/preprocess",
      "/api/agent/run",
      "/api/agent/stop/42",
      "/api/agent/nl2agent/run",
      "/api/skills/nl2skill/run",
      "/api/trajectory/cleanup/schedule",
      "/api/conversation/agent_groups?view=trajectory",
      "/api/ops/v1/monitoring/models/refresh",
      "/api/system_configurations/recommendations",
      "/api/voice/stt/ws?lang=en",
    ]) {
      const url = base + path;
      const rule = ruleFor(url);
      assert.equal(rule.target, gateway, url);
      assert.equal(rule.rewrite(url), "/_web" + path, url);
    }
    assert.equal(ruleFor(base + "/api/voice/stt/ws").ws, true);
    assert.equal(ruleFor(base + "/zh/newchat"), undefined);
    if (base) assert.equal(ruleFor("/api/user/signin"), undefined);
  });

  test(`Vite routes branding to Management via Gateway and attachments to storage under ${base || "/"}`, () => {
    for (const path of [
      "/modelengine-logo.png",
      "/modelengine-logo2.png",
      "/browser-tab-logo.jpg",
      "/home-logo.png?v=aa11",
      "/locales/en/custom.json",
      "/locales/zh/custom.json",
    ]) {
      const url = base + path;
      const rule = ruleFor(url);
      assert.equal(rule.target, gateway, url);
      assert.equal(rule.rewrite(url), "/api/web_branding/assets" + path);
    }
    assert.equal(ruleFor(base + "/locales/en/common.json"), undefined);
    assert.equal(ruleFor(base + "/home-logo.png.old"), undefined);
    const path = "/nexent/attachments/owner/report%20name.txt?a=x%2Fy&a=2";
    const rule = ruleFor(base + path);
    assert.equal(rule.target, minio);
    assert.equal(rule.rewrite(base + path), path);
  });

  test(`Vite supplies the actual Web entry only for Agent Cards under ${base || "/"}`, () => {
    const card = "/nb/a2a/demo/.well-known/agent-card.json";
    for (const [method, path, encrypted, isCard] of [
      ["GET", card + "?filter=a%2Fb", false, true],
      ["GET", "/api" + card, true, true],
      ["GET", card + "/", true, false],
      ["POST", card, true, false],
      ["GET", card + ".old", true, false],
      ["GET", "/api/nb/v1/agents?path=" + card, false, false],
    ]) {
      const req = {
        method,
        url: base + path,
        socket: { encrypted },
        headers: {
          host: "[::1]:30000",
          "x-nexent-web-base": "https://ignored.invalid",
        },
      };
      const rule = ruleFor(req.url);
      assert.equal(rule.target, gateway, req.url);
      assert.equal(rule.bypass(req), undefined);
      assert.equal(req.url, isCard ? "/_web" + path : path);
      assert.equal(
        req.headers["x-nexent-web-base"],
        isCard
          ? (encrypted ? "https" : "http") + "://[::1]:30000" + base
          : undefined
      );
    }
  });
}
