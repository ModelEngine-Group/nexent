// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, test } from "@playwright/test";

const origin = process.env.NEXENT_E2E_BASE_URL || "http://127.0.0.1:3000";
const base = (process.env.NEXT_PUBLIC_BASE_PATH || "").replace(/\/$/, "");

test.describe("before the SPA starts", () => {
  test.use({ javaScriptEnabled: false });

  test("the static entry has a blank title and a transparent icon", async ({
    page,
  }) => {
    await page.goto(origin + base + "/zh");
    await expect(page).toHaveTitle("");
    const icons = page.locator('head link[rel~="icon"]');
    await expect(icons).toHaveCount(1);
    await expect(icons).toHaveAttribute("href", /^data:image\/svg\+xml,/);
  });
});

test("static host preserves language, query, deep links and missing asset status", async ({
  request,
}) => {
  const redirect = await request.get(
    origin + base + "/evaluation/123?tab=detail",
    {
      headers: { Cookie: "NEXT_LOCALE=en", "Accept-Language": "zh" },
      maxRedirects: 0,
    }
  );
  expect(redirect.status()).toBe(307);
  expect(new URL(redirect.headers().location, origin).pathname).toBe(
    base + "/en/evaluation/123"
  );
  expect(new URL(redirect.headers().location, origin).search).toBe(
    "?tab=detail"
  );
  for (const path of [
    "/zh",
    "/en/agents/33",
    "/zh/evaluation/33",
    "/en/share/newly-created",
  ]) {
    const response = await request.get(origin + base + path);
    expect(response.status()).toBe(200);
    expect(await response.text()).toContain('id="root"');
  }
  for (const path of [
    "/unregistered",
    "/en/unknown",
    "/assets/missing.js",
    "/en/share/missing.js",
  ]) {
    expect((await request.get(origin + base + path)).status()).toBe(404);
  }
});

test("a share URL keeps its ID and loads current branding after reload", async ({
  page,
}) => {
  let englishName = "Browser Test";
  const errors: string[] = [];
  const reads: URL[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("request", (request) => reads.push(new URL(request.url())));
  await page.route("**/api/**", (route) =>
    route.fulfill({
      status: 404,
      json: { detail: "Shared fixture is no longer available" },
    })
  );
  await page.route("**/api/web_branding/assets/locales/*/custom.json*", (route) =>
    route.fulfill({
      json: {
        productName: route.request().url().includes("/locales/en/")
          ? englishName
          : "浏览器测试",
      },
    })
  );
  await page.route("**/api/web_branding/assets/modelengine-logo.png*", (route) =>
    route.fulfill({
      contentType: "image/png",
      body: Buffer.from(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
        "base64"
      ),
    })
  );
  const url = origin + base + "/en/share/newly-created?from=bookmark";
  await page.goto(url);
  await expect(page.getByRole("alert")).toContainText(
    "Shared fixture is no longer available"
  );
  await expect(page).toHaveTitle(englishName);
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.locator("head title")).toHaveCount(1);
  await expect(page.locator('meta[name="description"]')).toHaveAttribute(
    "content",
    "A powerful AI agent platform for intelligent conversations and automation"
  );
  const logo = base + "/api/web_branding/assets/modelengine-logo.png";
  await expect(page.locator('link[rel="icon"]')).toHaveAttribute("href", logo);
  englishName = "Updated Browser Test";
  await page.reload();
  await expect(page).toHaveTitle(englishName);
  await expect(page.locator('link[rel="icon"]')).toHaveAttribute("href", logo);
  await expect(page.getByRole("alert")).toContainText(
    "Shared fixture is no longer available"
  );
  expect(page.url()).toBe(url);
  expect(
    reads.filter((read) => read.pathname === base + "/api/share/newly-created")
  ).toHaveLength(2);
  for (const path of [
    base + "/api/web_branding/assets/locales/zh/custom.json",
    base + "/api/web_branding/assets/locales/en/custom.json",
    logo,
  ]) {
    const requests = reads.filter((read) => read.pathname === path);
    expect(requests.length).toBeGreaterThanOrEqual(2);
    for (const read of requests) expect(read.search).toBe("");
  }

  const other = origin + base + "/zh/share/other-record?from=history#message";
  await page.route("**/api/share/other-record", (route) =>
    route.fulfill({ status: 404, json: { detail: "Other share has expired" } })
  );
  await page.goto(other);
  await expect(page).toHaveTitle("浏览器测试");
  await expect(page.locator('meta[name="description"]')).toHaveAttribute(
    "content",
    "一个强大的 AI 智能体平台，支持智能对话与流程自动化"
  );
  await expect(page.getByRole("alert")).toContainText(
    "Other share has expired"
  );
  await page.goBack();
  await expect(page).toHaveURL(url);
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.getByRole("alert")).toContainText(
    "Shared fixture is no longer available"
  );
  await page.goForward();
  await expect(page).toHaveURL(other);
  await expect(page.locator("html")).toHaveAttribute("lang", "zh");
  await expect(page.getByRole("alert")).toContainText(
    "Other share has expired"
  );
  expect(errors).toEqual([]);
});
