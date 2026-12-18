// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { errors, expect, Page } from "playwright/test";
import type { TestUser } from "../runner/runtime-config";
import { appPath } from "../runner/runtime-config";

export class AuthPage {
  constructor(readonly page: Page) {}

  async openProtected(path = "/agents"): Promise<void> {
    await this.page.goto(appPath(path), { waitUntil: "domcontentloaded" });
  }

  async expectLoggedOut(): Promise<void> {
    await expect(this.page.getByRole("button", { name: "登录账户" })).toBeVisible();
  }

  async login(user: TestUser): Promise<number> {
    const signIn = this.page.getByRole("button", { name: "登录账户" });
    const reauthenticate = this.page.getByRole("dialog", { name: "登录已过期" })
      .getByRole("button", { name: "立即登录" });
    if (!(await reauthenticate.isVisible())) {
      try {
        await signIn.click({ timeout: 2_000 });
      } catch (error) {
        if (!(error instanceof errors.TimeoutError)) throw error;
        // The initial deployment-info request may display this dialog while
        // Playwright is waiting for the ordinary login button to be clickable.
        if (!(await reauthenticate.isVisible())) await signIn.click();
      }
    }
    if (await reauthenticate.isVisible()) await reauthenticate.click();
    await this.page.getByPlaceholder(/^(your@email\.com|请输入邮箱或用户名)$/).first().fill(user.username);
    await this.page.getByPlaceholder("请输入密码").first().fill(user.password);
    const [response] = await Promise.all([
      this.page.waitForResponse((candidate) => candidate.url().includes("/api/user/signin") && candidate.request().method() === "POST"),
      this.page.getByRole("button", { name: "登录", exact: true }).click(),
    ]);
    await expect(this.page.getByRole("button", { name: "登录账户" })).toBeHidden();
    return response.status();
  }

  async expectCurrentUser(user: TestUser): Promise<void> {
    const response = await this.page.request.get("/api/user/current_user_info");
    expect(response.ok()).toBeTruthy();
    const body = JSON.stringify(await response.json());
    expect(body).toContain(user.username);
  }

  async logout(): Promise<number> {
    const avatar = this.page.locator(".ant-avatar").first();
    await expect(avatar).toBeVisible();
    await avatar.click();
    await this.page.getByRole("menuitem", { name: /退出登录/ }).click();
    const [response] = await Promise.all([
      this.page.waitForResponse((candidate) => candidate.url().includes("/api/user/logout")),
      this.page.getByRole("button", { name: "确定", exact: true }).click(),
    ]);
    await this.expectLoggedOut();
    return response.status();
  }

  /** Language options sit in a second-level submenu, so expand it before clicking. */
  async switchLanguageTo(option: string): Promise<void> {
    const accountButton = this.page.getByRole("button", { name: /^(用户设置|User settings)$/, exact: true }).last();
    await expect(accountButton).toBeVisible();
    await accountButton.click();

    const languageEntry = this.page.getByRole("menuitem", { name: /语言设置|Language/ }).last();
    await expect(languageEntry).toBeVisible();
    await languageEntry.hover();

    const target = this.page.getByRole("menuitem", { name: new RegExp(`^${option}$`) }).last();
    await expect(target).toBeVisible();
    await target.click();
  }
}
