// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";

journey("NSC-ALLOWLIST-D4-001", async ({ page, contract }) => {
  const rules = [
    { type: "domain", address: "api.example.com", port: 443 },
    { type: "ip", address: "10.20.30.40", port: 8080 },
  ];
  const writes: unknown[] = [];
  const otherWrites: string[] = [];
  let applied = true;
  await page.context().addCookies([
    {
      name: "nexent_token_expires_at",
      value: String(Math.floor(Date.now() / 1000) + 3600),
      url: process.env.NEXENT_BASE_URL ?? "http://localhost:3000",
    },
  ]);
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === "/api/user/current_user_info") {
      return route.fulfill({
        json: {
          data: {
            user: {
              user_id: "sandbox-admin",
              tenant_id: "sandbox-tenant",
              user_email: "admin@example.invalid",
              user_role: "SU",
              roles: ["SU"],
              auth_provider: "local",
              group_ids: [],
              permissions: [
                "ops.configuration:read",
                "ops.configuration:update",
              ],
              accessiblePages: ["ops-configuration"],
            },
          },
        },
      });
    }
    if (path === "/api/tenant_config/deployment_version") {
      return route.fulfill({
        json: {
          deployment_version: "full",
          app_version: "test",
          status: "success",
        },
      });
    }
    if (path === "/api/system_configurations/sandbox_network_allowlist") {
      if (request.method() === "PUT") {
        writes.push(request.postDataJSON());
        applied = false;
      }
      const version = writes.length + 3;
      return route.fulfill({
        json: {
          rules: writes.length ? rules.slice(1) : rules,
          network_mode: "restricted",
          status: applied ? "applied" : "pending",
          desired_version: version,
          applied_version: applied ? version : null,
        },
      });
    }
    if (path === "/api/system_configurations") {
      if (request.method() !== "GET") otherWrites.push(request.method());
      return route.fulfill({ json: { items: [], total: 0 } });
    }
    if (path === "/api/platform/quota/overview") {
      return route.fulfill({ json: { tenants: [] } });
    }
    if (path.endsWith("/quota/usage")) {
      return route.fulfill({ json: { warning_enabled: false } });
    }
    if (path === "/api/groups/list") {
      return route.fulfill({ json: { data: [], total: 0, message: "ok" } });
    }
    if (path === "/api/notifications") {
      return route.fulfill({
        json: { data: { items: [], pagination: { total: 0 } } },
      });
    }
    return route.fulfill({ json: { data: {} } });
  });

  const steps = contract.expectedIds("steps");
  const assertions = contract.expectedIds("assertions");
  const filter = page.getByRole("switch", { name: "仅看未保存的修改" });
  const configure = page.getByRole("button", { name: /^配\s*置$/ });
  const modal = page.getByRole("dialog", { name: "沙箱可访问地址" });
  const address = modal.getByRole("textbox", { name: "地址", exact: true });
  const ports = modal.getByRole("spinbutton", { name: "端口" });
  const port = ports.first();
  const selectType = async (row: number, label: "IP" | "域名") => {
    await modal.locator(".ant-select").nth(row).click();
    await page
      .locator(".ant-select-dropdown:visible .ant-select-item-option-content")
      .filter({ hasText: label === "IP" ? /^IP$/ : /^域名$/ })
      .click();
    await expect(page.locator(".ant-select-dropdown:visible")).toHaveCount(0);
  };
  const save = modal.getByRole("button", { name: "保存白名单" });
  const remove = modal.getByRole("button", { name: /删\s*除/ }).first();
  const confirm = page.locator(".ant-popconfirm:visible");
  const summary = page.getByTestId("config-content");

  await contract.precondition(
    contract.expectedIds("preconditions")[0],
    async () => {
      await page.goto("/zh/ops/configuration");
      await page.getByRole("tab", { name: "系统参数" }).click();
      await expect(filter).toBeVisible();
    },
  );
  await contract.step(steps[0], async () => {
    await filter.click();
    await expect(filter).toBeChecked();
    await page.getByText("沙箱管理", { exact: true }).click();
    await expect(filter).toHaveCount(0);
    await expect(summary).toContainText("共 2 条网络设置，已生效 2 条");
    await expect(summary).not.toContainText(/已保存版本|已生效版本/);
    // A Runtime can lose its receipt without an administrator saving a new revision.
    applied = false;
    await expect(summary).toContainText("共 2 条网络设置，已生效 0 条");
    await expect(summary).toContainText("待生效");
    applied = true;
    await expect(summary).toContainText("共 2 条网络设置，已生效 2 条");
    await configure.click();
    await expect(modal).toContainText("名单为空时，沙箱无法联网。");
    await expect(modal.getByRole("button", { name: "新增地址" })).toBeVisible();
  });
  await contract.step(steps[1], async () => {
    await selectType(0, "IP");
    await expect(modal.getByText("请输入正确的IP地址")).toBeVisible();
    await expect(address.first()).toHaveValue("api.example.com");
    await selectType(1, "域名");
    await expect(modal.getByText("请输入正确的域名地址")).toBeVisible();
    await expect(address.nth(1)).toHaveValue("10.20.30.40");
    await selectType(0, "域名");
    await expect(modal.getByText("请输入正确的IP地址")).toHaveCount(0);
    await expect(modal.getByText("请输入正确的域名地址")).toBeVisible();
    await selectType(1, "IP");
    await expect(modal.getByText("请输入正确的域名地址")).toHaveCount(0);

    const up = modal.getByRole("button", { name: "Increase Value" }).first();
    const down = modal.getByRole("button", { name: "Decrease Value" }).first();
    await up.click();
    await expect(port).toHaveValue("444");
    await down.click();
    await expect(port).toHaveValue("443");
    await port.fill("1");
    await expect(down).toBeDisabled();
    await port.fill("65535");
    await expect(up).toBeDisabled();
    await expect(ports.nth(1)).toHaveValue("8080");

    // Wait for the modal opening animation to settle before measuring the row.
    await port.click();
    const top = await port.evaluate((node) => node.getBoundingClientRect().top);
    await address.first().fill("invalid");
    await address.nth(1).fill("10.20.30.400");
    await expect(modal.getByText("请输入正确的域名地址")).toBeVisible();
    await expect(modal.getByText("请输入正确的IP地址")).toBeVisible();
    await port.fill("");
    await save.click();
    await expect(modal.getByText("请输入正确的端口号")).toBeVisible();
    await expect(modal).not.toContainText(/integer|\d,port/);
    await expect
      .poll(() => port.evaluate((node) => node.getBoundingClientRect().top))
      .toBe(top);
    await address.first().fill("30.40.50.60");
    await selectType(0, "IP");
    await expect(modal.getByText("请输入正确的域名地址")).toHaveCount(0);
    await expect(modal.getByText("请输入正确的IP地址")).toHaveCount(1);
    expect(writes).toHaveLength(0);
  });
  await contract.step(steps[2], async () => {
    await modal.getByRole("button", { name: /取\s*消/ }).click();
    await configure.click();
    await expect(address.first()).toHaveValue("api.example.com");
    await modal.getByText("清空名单").click();
    await expect(confirm).toContainText(
      "确定清空所有网络设置吗？删除后无法恢复。",
    );
    await confirm.getByRole("button", { name: "清空名单" }).click();
    await expect(address).toHaveCount(0);
    await modal.getByRole("button", { name: /取\s*消/ }).click();
    await configure.click();
    await expect(address).toHaveCount(2);
    expect(writes).toHaveLength(0);
    await remove.click();
    await expect(confirm).toContainText(
      "确定删除这条网络设置吗？删除后无法恢复。",
    );
    await confirm.getByRole("button", { name: /删\s*除/ }).click();
    await save.click();
    await expect(summary).toContainText("共 1 条网络设置，已生效 0 条");
    await expect(summary).toContainText("待生效");
    applied = true;
    await page.getByRole("button", { name: /刷新/ }).click();
  });
  await contract.assertion(assertions[0], async () => {
    await expect(configure).toBeEnabled();
    await expect(filter).toHaveCount(0);
    expect(otherWrites).toHaveLength(0);
  });
  await contract.assertion(assertions[1], async () => {
    expect(writes).toEqual([{ expected_version: 3, rules: [rules[1]] }]);
    await expect(summary).toContainText("共 1 条网络设置，已生效 1 条");
    await expect(summary).not.toContainText(/已保存版本|已生效版本|待生效/);
  });
});
