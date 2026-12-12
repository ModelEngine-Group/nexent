// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, test } from "playwright/test";
import { KnowledgePage } from "./knowledge.page";

for (const label of ["分片详情", "分片详情 0", "分片详情 12"]) {
  test(`retrieve searches the entire knowledge base through the ${label} tab`, async ({ page }) => {
    await page.route("https://kb.test/", route => route.fulfill({
      contentType: "text/html; charset=utf-8",
      body: `
        <button role="tab" onclick="document.querySelector('input').hidden = false">${label}</button>
        <button>查看分片</button><button>查看分片</button>
        <input hidden aria-label="搜索分片内容"><output></output>
        <script>
          document.querySelector("input").onkeydown = async event => {
            if (event.key !== "Enter") return;
            const response = await fetch("/api/indices/search/hybrid", {
              method: "POST", body: event.target.value
            });
            document.querySelector("output").textContent = (await response.json()).results[0].content;
          };
        </script>`,
    }));
    await page.route("**/api/indices/search/hybrid", route =>
      route.fulfill({ json: { results: [{ content: "alpha NX-92831" }], query: route.request().postData() } }));
    await page.goto("https://kb.test/");
    const result = await new KnowledgePage(page).retrieve("alpha", "NX-92831");
    expect(result.body).toMatchObject({ query: "alpha" });
  });
}

test("a matching file name alone cannot prove retrieval", async ({ page }) => {
  await page.route("https://kb.test/", route => route.fulfill({
    contentType: "text/html; charset=utf-8",
    body: `
      <button role="tab">分片详情 1</button>
      <input aria-label="搜索分片内容" onkeydown="fetch('/api/indices/search/hybrid', { method: 'POST' })">
      <span>alpha-NX-92831.txt</span>`,
  }));
  await page.route("**/api/indices/search/hybrid", route =>
    route.fulfill({ json: { results: [{ filename: "alpha-NX-92831.txt", content: "unrelated" }] } }));
  await page.goto("https://kb.test/");
  await expect(new KnowledgePage(page).retrieve("alpha", "NX-92831")).rejects.toThrow("omitted marker");
});
