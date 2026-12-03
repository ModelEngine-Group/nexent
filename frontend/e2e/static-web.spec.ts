// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, test } from "@playwright/test";

const origin = process.env.NEXENT_E2E_BASE_URL || "http://127.0.0.1:3000";
const base = (process.env.NEXT_PUBLIC_BASE_PATH || "").replace(/\/$/, "");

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

test("a freshly opened share URL renders the actual ID and one branding revision after reload", async ({
  page,
}) => {
  const revision = "a".repeat(32);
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
      json: { productName: "Nexent Browser Test" },
      headers: { ETag: '"' + revision + '"' },
    })
  );
  await page.route("**/api/web_branding/assets/modelengine-logo.png*", (route) =>
    route.fulfill({ status: 404 })
  );
  const url = origin + base + "/en/share/newly-created?from=bookmark";
  await page.goto(url);
  await expect(page.getByRole("alert")).toContainText(
    "Shared fixture is no longer available"
  );
  await expect(page).toHaveTitle("Nexent Browser Test");
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await page.reload();
  await expect(page.getByRole("alert")).toContainText(
    "Shared fixture is no longer available"
  );
  expect(page.url()).toBe(url);
  expect(
    reads.filter((read) => read.pathname === base + "/api/share/newly-created")
  ).toHaveLength(2);
  const secondary = reads.filter(
    (read) =>
      read.pathname === base + "/api/web_branding/assets/locales/en/custom.json" ||
      read.pathname === base + "/api/web_branding/assets/modelengine-logo.png"
  );
  expect(secondary.length).toBeGreaterThanOrEqual(4);
  for (const read of secondary)
    expect(read.searchParams.get("rev")).toBe(revision);

  const other = origin + base + "/zh/share/other-record?from=history#message";
  await page.route("**/api/share/other-record", (route) =>
    route.fulfill({ status: 404, json: { detail: "Other share has expired" } })
  );
  await page.goto(other);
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
