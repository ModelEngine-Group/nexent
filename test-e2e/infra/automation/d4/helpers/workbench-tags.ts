// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, type Locator, type Page } from "playwright/test";

export function tagFilterButton(root: Locator) {
  // A selected value adds a count to the accessible name.
  return root.getByRole("button", { name: /^按标签筛选(?:\s*\d+)?$/ });
}

export async function checkTagPanel(page: Page, drawer: Locator, selectFinance = false) {
  const trigger = tagFilterButton(drawer);
  await trigger.click();
  await expect(trigger).toHaveAttribute("aria-expanded", "true");
  const group = page.getByRole("group", { name: "Business", exact: true });
  const finance = group.getByRole("checkbox", { name: "Finance", exact: true });
  await expect(finance).toBeVisible();
  await expect(finance).not.toBeChecked();
  if (selectFinance) {
    await finance.check();
    await expect(finance).toBeChecked();
    await expect(trigger).toHaveAccessibleName(/^按标签筛选\s*1$/);
    await expect.poll(async () => {
      const button = await trigger.boundingBox();
      const panel = await group.boundingBox();
      return panel!.y - button!.y - button!.height;
    }).toBeGreaterThanOrEqual(-1);
  }
  await trigger.click();
  await expect(trigger).toHaveAttribute("aria-expanded", "false");
  await expect(group).toBeHidden();
}
