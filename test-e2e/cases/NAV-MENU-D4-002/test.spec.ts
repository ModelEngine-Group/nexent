// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import fs from "node:fs";
import path from "node:path";
import { expect, type Page, type Route } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";

const baseUrl = process.env.NEXENT_BASE_URL ?? "http://localhost:3000";
const repository = process.env.NEXENT_REPO ?? process.cwd();

type PageChunkHold = {
  chunks: string[];
  gate: Promise<void>;
  release: () => void;
};

// The SPA routes are lazy `import()` page modules. A navigation request for
// `/zh/models` or `/zh/resource-manage` is only a document request on a full
// load; in-app navigation fetches the route's `assets/page-*.js` chunk instead.
async function holdPageChunks(tab: Page): Promise<PageChunkHold> {
  const hold: PageChunkHold = { chunks: [], gate: Promise.resolve(), release: () => {} };
  await tab.route((url) => /\/assets\/page-[^/]+\.js$/.test(url.pathname), async (route) => {
    hold.chunks.push(new URL(route.request().url()).pathname);
    await hold.gate;
    await route.continue();
  });
  return hold;
}

function pauseChunks(hold: PageChunkHold): void {
  hold.gate = new Promise<void>((resolve) => { hold.release = resolve; });
}

journey("NAV-MENU-D4-002", async ({ page, contract }) => {
  await contract.precondition(contract.expectedIds("preconditions")[0], async () => {
    expect((await page.request.get(baseUrl)).ok()).toBe(true);
  });

  const writes: string[] = [];
  const holds: PageChunkHold[] = [];
  const pages: Page[] = [];
  contract.deferCleanup(async () => {
    holds.forEach((hold) => hold.release());
    await Promise.all(pages.filter((tab) => tab !== page).map((tab) => tab.close()));
  });

  // Keep both locale tabs in the journey's traced context so a failed check
  // leaves a screenshot and a trace of the tab that actually showed the skeleton.
  const context = page.context();
  await context.addCookies([{
    name: "nexent_token_expires_at",
    value: String(Math.floor(Date.now() / 1000) + 3600),
    url: baseUrl,
  }]);

  await contract.step(contract.expectedIds("steps")[0], async () => {
    await contract.assertion(contract.expectedIds("assertions")[0], async () => {
      for (const locale of ["zh", "en"]) {
        const tab = pages.length === 0 ? page : await context.newPage();
        pages.push(tab);
        const labels = JSON.parse(fs.readFileSync(path.join(repository, `frontend/public/locales/${locale}/common.json`), "utf8"));
        const json = (route: Route, body: unknown) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
        await tab.route("**/api/**", (route) => {
          const pathname = new URL(route.request().url()).pathname;
          const isReadOnlyPost = ["/api/groups/list", "/api/tenants/tenant-list", "/api/users/list"].includes(pathname) && route.request().method() === "POST";
          if (route.request().method() !== "GET" && !isReadOnlyPost) writes.push(pathname);
          return json(route, {});
        });
        await tab.route("**/api/tenant_config/deployment_version", (route) => json(route, { deployment_version: "speed", status: "success" }));
        await tab.route("**/api/user/current_user_info", (route) => json(route, { data: { user: { user_id: "loading-fixture", tenant_id: "loading-tenant", user_role: "SPEED", user_email: "loading@nexent.test", permissions: [], accessiblePages: ["/agents", "/models", "/resource-manage"], groupIds: [] } } }));
        await tab.route("**/api/groups/list", (route) => json(route, { data: [], total: 0 }));
        await tab.route("**/api/tag-libraries", (route) => json(route, []));
        await tab.route("**/api/agent/list/page?*", (route) => json(route, { items: [], pagination: { page: 1, page_size: 10, total: 0, total_pages: 0 } }));
        await tab.goto(`${baseUrl}/${locale}/agents`);
        const nav = tab.getByRole("navigation");
        const modelButton = nav.getByRole("button", { name: labels["sidebar.modelConfig"], exact: true });
        await expect(modelButton).toBeVisible();
        await expect(modelButton).toBeEnabled();
        await expect(tab.locator(".route-loading-skeleton")).toHaveCount(0);
        const hold = await holdPageChunks(tab);
        holds.push(hold);
        pauseChunks(hold);
        await modelButton.press("Enter");
        await expect.poll(() => hold.chunks.length, { message: `hold the ${locale} models page chunk` }).toBeGreaterThan(0);
        const skeleton = tab.locator(".route-loading-skeleton:visible");
        await expect(skeleton).toBeVisible();
        await expect(skeleton.getByRole("heading")).toHaveText(labels["sidebar.modelConfig"]);
        await expect(skeleton.locator("h1 .route-skeleton-title")).toBeVisible();
        await expect(skeleton.locator("h1 .sr-only")).toHaveCSS("position", "absolute");
        await expect(skeleton).toHaveText(labels["sidebar.modelConfig"]);
        expect(await skeleton.locator(".route-skeleton-bone").count()).toBeGreaterThan(5);
        await expect(skeleton.locator("button, input, select")).toHaveCount(0);
        const shimmer = await skeleton.locator(".route-skeleton-bone").first().evaluate((element) => ({ name: getComputedStyle(element, "::after").animationName, state: getComputedStyle(element, "::after").animationPlayState }));
        expect(shimmer).toEqual({ name: "route-skeleton-shimmer", state: "running" });
        await expect(nav.getByRole("button", { name: labels["sidebar.resourceManage"], exact: true })).toBeEnabled();
        await tab.setViewportSize({ width: 320, height: 720 });
        expect(await skeleton.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
        await tab.emulateMedia({ reducedMotion: "reduce" });
        expect(await skeleton.locator(".route-skeleton-bone").first().evaluate((element) => getComputedStyle(element, "::after").animationName)).toBe("none");
        await tab.emulateMedia({ reducedMotion: "no-preference" });
        await tab.setViewportSize({ width: 1280, height: 720 });
      }
      expect(writes).toEqual([]);
    });
  });

  await contract.step(contract.expectedIds("steps")[1], async () => {
    await contract.assertion(contract.expectedIds("assertions")[1], async () => {
      for (const [index, tab] of pages.entries()) {
        const locale = index === 0 ? "zh" : "en";
        const labels = JSON.parse(fs.readFileSync(path.join(repository, `frontend/public/locales/${locale}/common.json`), "utf8"));
        const hold = holds[index];
        const chunkCount = hold.chunks.length;
        await tab.getByRole("navigation").getByRole("button", { name: labels["sidebar.resourceManage"], exact: true }).press("Enter");
        await expect.poll(() => hold.chunks.length, { message: `hold the ${locale} resource-manage page chunk` }).toBeGreaterThan(chunkCount);
        await expect(tab.locator(".route-loading-skeleton:visible").getByRole("heading")).toHaveText(labels["sidebar.resourceManage"]);
        hold.release();
        await expect(tab).toHaveURL(new RegExp(`/${locale}/resource-manage$`));
        await expect(tab.locator(".route-loading-skeleton")).toHaveCount(0);
        await expect(tab.getByRole("main").getByRole("heading").first()).toBeVisible();
      }
      expect(writes).toEqual([]);
    });
  });

  await contract.step(contract.expectedIds("steps")[2], async () => {
    await contract.assertion(contract.expectedIds("assertions")[2], async () => {
      for (const [index, tab] of pages.entries()) {
        const locale = index === 0 ? "zh" : "en";
        const labels = JSON.parse(fs.readFileSync(path.join(repository, `frontend/public/locales/${locale}/common.json`), "utf8"));
        const hold = holds[index];
        pauseChunks(hold);
        const chunkCount = hold.chunks.length;
        await tab.getByRole("button", { name: labels["accountMenu.open"], exact: true }).click();
        await tab.getByRole("link", { name: labels["profile.title"], exact: true }).click();
        await expect.poll(() => hold.chunks.length, { message: `hold the ${locale} users page chunk` }).toBeGreaterThan(chunkCount);
        const skeleton = tab.locator(".route-loading-skeleton:visible");
        await expect(skeleton).toHaveAttribute("data-layout", "table");
        await expect(skeleton.locator(".route-skeleton-title")).toBeVisible();
        await expect(skeleton.getByRole("heading")).toHaveCount(0);
        await expect(skeleton).toHaveText("");
        hold.release();
        await expect(tab).toHaveURL(new RegExp(`/${locale}/users$`));
        await expect(tab.locator(".route-loading-skeleton")).toHaveCount(0);
      }
      expect(writes).toEqual([]);
    });
  });
});
