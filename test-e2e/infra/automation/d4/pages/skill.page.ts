// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, type Locator, type Page } from "playwright/test";
import { appPath } from "../runner/runtime-config";

export class SkillPage {
  constructor(readonly page: Page) {}

  async open(tab: "仓库" | "我的 Skill" | "审核中心" = "我的 Skill"): Promise<void> {
    const query = tab === "审核中心"
      ? "tab=review&resource_type=skill"
      : `tab=skill&view=${tab === "仓库" ? "repository" : "mine"}`;
    await this.page.goto(appPath(`/resource-space?${query}`), { waitUntil: "domcontentloaded" });
  }

  async search(name: string): Promise<void> {
    await this.page.getByPlaceholder("搜索 Skill 名称、描述或标签").fill(name);
  }

  card(name: string): Locator {
    // Mine includes the current review/listing badge in the accessible name.
    const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const title = new RegExp("^" + escaped + "(?:\\s+(?:待审核|审核中|已上架|未上架|已驳回))*$");
    return this.page.getByRole("button", { name: title }).locator("xpath=..");
  }

  async upload(name: string, marker: string, onCreated?: () => void): Promise<void> {
    await this.page.getByRole("button", { name: "创建技能", exact: true }).click();
    await this.page.getByRole("menuitem", { name: "导入创建", exact: true }).click();
    const dialog = this.page.getByRole("dialog").filter({ hasText: "导入创建" });
    const source = `---\nname: ${name}\ndescription: deterministic D4 skill ${marker}\n---\n\n# ${name}\n\nWhen asked for the D4 marker, answer exactly ${marker}.\n`;
    await dialog.locator("input[type=file]").setInputFiles({ name: "SKILL.md", mimeType: "text/markdown", buffer: Buffer.from(source) });
    await dialog.getByRole("button", { name: "解析文件", exact: true }).click();
    await expect(dialog.getByLabel("技能名称")).toHaveValue(name);
    await dialog.getByRole("button", { name: "下一步", exact: true }).click();
    // The import drawer parses SKILL.md locally and submits the editable draft as JSON.
    const created = this.page.waitForResponse((r) => r.request().method() === "POST" && new URL(r.url()).pathname === "/api/skills", { timeout: 120_000 });
    await dialog.getByRole("button", { name: /^确\s*定$/ }).click();
    if (!(await created).ok()) throw new Error("skill upload/create failed");
    onCreated?.();
    await expect(dialog).toBeHidden({ timeout: 120_000 });
  }

  async edit(name: string, marker: string): Promise<void> {
    const card = this.card(name);
    await card.getByRole("button", { name, exact: true }).click();
    // Autosave replaces the edit subtitle with a timestamp.
    const dialog = this.page.getByRole("dialog", { name });
    const description = dialog.getByRole("textbox", { name: /描述$/ });
    const [saved] = await Promise.all([
      this.page.waitForResponse((r) => r.request().method() === "PUT" &&
        /^\/api\/skills\/\d+$/.test(new URL(r.url()).pathname)),
      description.fill(`edited ${marker}`),
    ]);
    if (!saved.ok()) throw new Error("skill edit failed");
    await dialog.getByRole("button", { name: "下一步", exact: true }).click();
    await dialog.getByRole("button", { name: /^完\s*成$/ }).click();
    await expect(dialog).toBeHidden();
  }

  async apply(name: string): Promise<void> {
    const card = this.card(name);
    await card.getByRole("button", { name: "更多操作", exact: true }).click();
    await this.page.getByRole("menuitem", { name: "申请上架", exact: true }).click();
    const dialog = this.page.getByRole("dialog").filter({ hasText: name });
    const confirm = dialog.getByRole("button", { name: /^确\s*定$/ });
    await expect(confirm).toBeVisible();
    const [submitted] = await Promise.all([
      this.page.waitForResponse((r) => r.request().method() === "POST" &&
        new URL(r.url()).pathname === "/api/reviews"),
      confirm.click(),
    ]);
    if (!submitted.ok()) throw new Error("skill listing application failed");
    await expect(dialog).toBeHidden();
  }

  async pendingReview(name: string): Promise<Locator> {
    await this.open("审核中心");
    const search = this.page.getByPlaceholder("搜索资源名称");
    await search.fill(name);
    await search.press("Enter");
    const row = this.page.locator(".resource-review-table tbody tr").filter({ hasText: name });
    await expect(row).toHaveCount(1);
    return row;
  }

  async approve(name: string, sourceId?: string): Promise<string> {
    // Single-step callers start on the reviewer's previous page.
    if (sourceId === undefined) await this.pendingReview(name);
    const row = this.page.locator(".resource-review-table tbody tr").filter({ hasText: name });
    await expect(row).toHaveCount(1);
    await row.getByRole("button", { name: /^通\s*过$/ }).click();
    const confirm = this.page.getByRole("dialog").filter({ hasText: "确定通过审核" });
    await expect(confirm).toBeVisible();
    const reviewed = this.page.waitForResponse((r) =>
      r.request().method() === "POST" && /\/api\/reviews\/[^/]+\/decision$/.test(new URL(r.url()).pathname)
    );
    await confirm.getByRole("button", { name: /^确\s*定$/ }).click();
    const response = await reviewed;
    if (!response.ok()) throw new Error("skill review approval failed");
    const result = await response.json();
    expect(result.resource_type).toBe("skill");
    if (sourceId !== undefined) expect(result.source_resource_id).toBe(sourceId);
    expect(result.status).toBe("approved");
    expect(result.repository_id).toMatch(/^[1-9][0-9]*$/);
    return result.repository_id;
  }

  async install(name: string, targetName: string, onInstalled?: () => void): Promise<void> {
    await this.open("仓库"); await this.search(name);
    const card = this.card(name);
    await card.getByRole("button", { name: /^安\s*装$/ }).click();
    const dialog = this.page.getByRole("dialog").filter({ hasText: "安装技能" });
    await dialog.getByPlaceholder("请输入 Skill 名称").fill(targetName);
    const installed = this.page.waitForResponse((r) => r.request().method() === "POST" && /skill.*install|install.*skill/i.test(r.url()));
    await dialog.getByRole("button", { name: /^安\s*装$/ }).click();
    if (!(await installed).ok()) throw new Error("skill copy/install failed");
    onInstalled?.();
    await expect(dialog).toBeHidden();
  }

  async delete(name: string): Promise<void> {
    await this.open("我的 Skill"); await this.search(name);
    const card = this.card(name);
    if (!(await card.count())) return;
    await card.getByRole("button", { name: /更多/ }).click();
    await this.page.getByRole("menuitem", { name: "删除", exact: true }).click();
    await this.page.getByRole("dialog").getByRole("button", { name: /^(删\s*除|确\s*定)$/ }).click();
    await expect(card).toHaveCount(0);
  }
}
