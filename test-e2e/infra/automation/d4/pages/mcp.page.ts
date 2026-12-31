// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, type Locator, type Page } from "playwright/test";
import { appPath } from "../runner/runtime-config";

export class McpPage {
  constructor(readonly page: Page) {}

  async openMine(): Promise<void> {
    await this.page.goto(appPath("/resource-space?tab=mcp&view=mine"), { waitUntil: "domcontentloaded" });
    await expect(this.page.getByRole("button", { name: /^添加\s*MCP\s*服务$/ })).toBeVisible();
  }

  card(name: string): Locator {
    return this.page.getByRole("button", { name, exact: true }).locator("xpath=..");
  }

  async search(name: string): Promise<void> {
    await this.page.getByPlaceholder(/^(搜索 MCP 服务名称、描述或标签|按名称或标签检索 MCP 服务)$/).fill(name);
    await expect(this.page.getByRole("heading", { name, exact: true })).toBeVisible({ timeout: 180000 });
  }

  async resolveId(name: string): Promise<number> {
    const id = await this.findId(name);
    if (id === null) throw new Error(`expected exactly one MCP ${name}, found 0`);
    return id;
  }

  async findId(name: string): Promise<number | null> {
    const response = await this.page.request.get("/api/mcp/list");
    if (!response.ok()) throw new Error(`MCP list returned ${response.status()}`);
    const body = await response.json();
    const rows = body.remote_mcp_server_list || body.data || [];
    const matches = rows.filter((row: any) => (row.remote_mcp_server_name || row.name) === name);
    if (matches.length === 0) return null;
    if (matches.length !== 1) throw new Error(`expected exactly one MCP ${name}, found ${matches.length}`);
    const id = Number(matches[0].mcp_id || matches[0].id);
    if (!Number.isInteger(id) || id <= 0) throw new Error(`MCP ${name} omitted its id`);
    return id;
  }

  private async openAdd(mode: string): Promise<Locator> {
    await this.page.getByRole("button", { name: /^添加\s*MCP\s*服务$/ }).click();
    const dialog = this.page.getByRole("dialog", { name: /^添加\s*MCP(?:\s*关闭)?$/ });
    const option = dialog.getByRole("radio", { name: new RegExp("^" + mode) });
    // Ant Design hides the radio input inside the visible mode card.
    await dialog.getByText(mode, { exact: true }).click();
    await expect(option).toBeChecked();
    return dialog;
  }

  private async submit(dialog: Locator): Promise<void> {
    const next = dialog.getByRole("button", { name: "下一步", exact: true });
    if (await next.isVisible()) await next.click();
    await dialog.getByRole("button", { name: /^(?:确\s*定|保存并添加)$/ }).click();
  }

  async addRemote(name: string, url: string): Promise<void> {
    const dialog = await this.openAdd("添加MCP服务器");
    await dialog.getByPlaceholder("请输入MCP名称").fill(name);
    await dialog.getByPlaceholder(/服务器URL/).fill(url);
    await dialog.getByPlaceholder("服务描述").fill(`controlled remote ${name}`);
    const response = this.page.waitForResponse((r) => /\/api\/.*mcp/i.test(r.url()) && r.request().method() === "POST");
    await this.submit(dialog);
    if (!(await response).ok()) throw new Error("Remote MCP creation failed");
    await this.search(name);
  }

  async addContainer(name: string, configJson: string, port: number): Promise<void> {
    const dialog = await this.openAdd("添加容器化MCP");
    await dialog.getByPlaceholder("请输入MCP服务器配置JSON").fill(configJson);
    await dialog.getByPlaceholder("请输入MCP名称").fill(name);
    await dialog.getByPlaceholder("请输入端口号").fill(String(port));
    await dialog.getByPlaceholder("服务描述").fill(`controlled container ${name}`);
    const deploying = this.page.waitForResponse(
      (response) => response.request().method() === "POST" && response.url().includes("/mcp/add-from-config/stream"),
      { timeout: 180_000 },
    );
    await this.submit(dialog);
    const response = await deploying;
    if (!response.ok()) {
      const error = new Error(`container MCP creation returned HTTP ${response.status()}`);
      error.name = "ProductFailure";
      throw error;
    }
    // The application cancels its SSE reader after either terminal event.
    // response.finished()/text() may therefore never provide a response body.
    // Observe the application's terminal UI state, then verify the committed
    // service through a read-only lookup; HTTP 200 alone is not success.
    await expect.poll(async () => {
      if (!(await dialog.isVisible())) return true;
      const save = dialog.getByRole("button", { name: /^(?:确\s*定|保存并添加)$/ });
      // While deploying the button changes its accessible label; do not let
      // isEnabled's locator wait abort the outer terminal-state polling.
      if (!(await save.isVisible())) return false;
      return save.isEnabled();
    }, { timeout: 180000, message: "container MCP deployment must reach a terminal UI state" }).toBe(true);
    if (await this.findId(name) === null) {
      const error = new Error("container MCP deployment completed without a registered service; inspect the owned deployment and server logs");
      error.name = "ProductFailure";
      throw error;
    }
    await this.search(name);
  }

  async addApi(name: string, serverUrl: string, openApiJson: string): Promise<void> {
    const dialog = await this.openAdd("通过API添加");
    await dialog.getByPlaceholder("请输入MCP名称").fill(name);
    await dialog.getByPlaceholder(/服务器地址|Server URL|服务地址/).fill(serverUrl);
    await dialog.getByPlaceholder("服务描述").fill(`controlled api ${name}`);
    await dialog.getByPlaceholder("请输入OpenAPI JSON配置").fill(openApiJson);
    await this.submit(dialog);
    await this.search(name);
  }

  async health(name: string): Promise<void> {
    const card = this.card(name);
    const [checked] = await Promise.all([
      this.page.waitForResponse((r) => /\/mcp\/.*health|\/mcp\/health|test-connection/i.test(r.url())),
      card.getByRole("button", { name: "连通性校验", exact: true }).click(),
    ]);
    if (!checked.ok()) {
      const detail = (await checked.text().catch(() => "")).slice(0, 1000);
      const failure = new Error(`MCP ${name} product health check returned ${checked.status()}: ${detail}`);
      failure.name = "ProductFailure";
      throw failure;
    }
    const body = await checked.json();
    if (body.status !== "success") {
      const failure = new Error(`MCP ${name} health response did not report success`);
      failure.name = "ProductFailure";
      throw failure;
    }
    // Mine renders health on the owned card, not in the old global toast.
    await expect(card.getByText("连接成功", { exact: true })).toBeVisible();
  }

  async setEnabled(name: string, enabled: boolean): Promise<void> {
    const card = this.card(name);
    const state = card.getByText(enabled ? "已启用" : "未启用", { exact: true });
    await expect(card.getByText(/^(?:已启用|未启用)$/)).toBeVisible();
    if (await state.isVisible()) return;
    await card.getByRole("button", { name: "更多操作", exact: true }).click();
    const path = enabled ? "/api/mcp/enable" : "/api/mcp/disable";
    const [response] = await Promise.all([
      this.page.waitForResponse((r) => r.request().method() === "POST" && new URL(r.url()).pathname === path, { timeout: 180_000 }),
      this.page.getByRole("menuitem", { name: enabled ? "启用" : "禁用", exact: true }).click(),
    ]);
    expect(response.ok()).toBe(true);
    await expect(state).toBeVisible({ timeout: 180_000 });
  }

  async enable(name: string): Promise<void> {
    await this.setEnabled(name, true);
  }

  async openTools(name: string, toolName: string): Promise<void> {
    await this.card(name).getByRole("button", { name, exact: true }).click();
    const dialog = this.page.getByRole("dialog");
    const tools = dialog.getByRole("region", { name: "工具", exact: true });
    await expect(tools).toBeVisible();
    const more = tools.getByRole("button", { name: /展开其余/ });
    const tool = tools.getByText(toolName, { exact: true });
    await expect(more.or(tool).first()).toBeVisible();
    if (!(await tool.isVisible())) await more.click();
    await expect(tool).toBeVisible();
    await dialog.getByRole("button", { name: "关闭", exact: true }).first().click();
    await expect(dialog).toBeHidden();
  }

  async delete(name: string): Promise<void> {
    await this.search(name);
    const card = this.card(name);
    await card.getByRole("button", { name: "更多操作", exact: true }).click();
    await this.page.getByRole("menuitem", { name: "删除", exact: true }).click();
    const dialog = this.page.locator(".ant-modal-confirm:visible");
    await expect(dialog).toBeVisible();
    const removed = this.page.waitForResponse((r) => r.request().method() === "DELETE" && /\/api\/.*mcp/i.test(r.url()));
    await dialog.getByRole("button", { name: /删\s*除|Delete/ }).click();
    const response = await removed;
    if (!response.ok()) throw new Error(`MCP delete returned ${response.status()}`);
    await expect(dialog).toBeHidden({ timeout: 120_000 });
    await expect(this.page.getByRole("heading", { name, exact: true })).toHaveCount(0);
  }
}
