// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, type Locator, type Page } from "playwright/test";

/** Agent knowledge retrieval settings dialog (AIDP branch). */
export class AidpRetrievalPage {
  constructor(readonly page: Page) {}

  dialog(): Locator {
    return this.page.getByRole("dialog").filter({ hasText: "知识库检索设置" });
  }

  englishDialog(): Locator {
    return this.page.getByRole("dialog").filter({ hasText: "Knowledge retrieval settings" });
  }

  async open(section: Locator): Promise<Locator> {
    await section.getByRole("button", { name: "配置", exact: true }).first().click();
    const dialog = this.dialog();
    await expect(dialog).toBeVisible();
    await expect(dialog.getByTestId("aidp-retrieval-form")).toBeVisible();
    return dialog;
  }

  number(dialog: Locator, label: string): Locator {
    return dialog.getByLabel(label, { exact: true });
  }

  async readNumber(dialog: Locator, label: string): Promise<number> {
    const value = await this.number(dialog, label).inputValue();
    return Number(value);
  }

  async setNumber(dialog: Locator, label: string, value: number | ""): Promise<void> {
    const input = this.number(dialog, label);
    await input.fill(value === "" ? "" : String(value));
    await input.blur();
  }

  rerankSwitch(dialog: Locator): Locator {
    return dialog.getByRole("switch", { name: "结果重排", exact: true });
  }

  async rerankState(dialog: Locator): Promise<boolean> {
    return (await this.rerankSwitch(dialog).getAttribute("aria-checked")) === "true";
  }

  async setRerank(dialog: Locator, enabled: boolean): Promise<void> {
    const toggle = this.rerankSwitch(dialog);
    if ((await toggle.isChecked()) !== enabled) await toggle.click();
    await expect(toggle).toBeChecked({ checked: enabled });
  }

  confirm(dialog: Locator): Locator {
    return dialog.getByRole("button", { name: /^(确定|Confirm|OK)$/ }).first();
  }

  cancel(dialog: Locator): Locator {
    return dialog.getByRole("button", { name: /^(取消|Cancel)$/ }).first();
  }

  async expectInvalid(dialog: Locator): Promise<void> {
    await expect(dialog.getByRole("alert").first()).toBeVisible();
    await expect(this.confirm(dialog)).toBeDisabled();
  }

  async expectValid(dialog: Locator): Promise<void> {
    await expect(this.confirm(dialog)).toBeEnabled();
  }
}
