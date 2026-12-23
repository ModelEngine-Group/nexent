// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";

journey("NSC-ALLOWLIST-D4-001", async ({ page, contract }) => {
  const rules = [
    { type: "domain", address: "api.example.com", port: 443 },
    { type: "ip", address: "10.20.30.40", port: 8080 },
  ];
  for (let n = 3; n <= 11; n++)
    rules.push({
      type: "domain",
      address: "node" + n + ".example.com",
      port: 443,
    });
  const reads: string[] = [];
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
              accessiblePages: ["/ops/configuration"],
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
        rules.splice(request.postDataJSON().index, 1);
      }
      const version = writes.length + 3;
      const params = new URL(request.url()).searchParams;
      const page = Number(params.get("page"));
      const pageSize = Number(params.get("page_size"));
      const read = request.method() === "GET";
      if (read) reads.push(params.toString());
      return route.fulfill({
        json: {
          total: rules.length,
          ...(read
            ? {
                page,
                page_size: pageSize,
                rules: rules.slice((page - 1) * pageSize, page * pageSize),
              }
            : {}),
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
  const filter = page.getByRole("switch", { name: "仅看已修改" });
  const configure = page.getByRole("button", { name: /^设\s*置$/ });
  const modal = page.getByRole("dialog", { name: "沙箱网络地址白名单" });
  const editor = modal.getByRole("textbox", { name: "地址", exact: true });
  const port = modal.getByRole("spinbutton", { name: "端口" });
  const edit = modal.getByRole("button", { name: "编辑", exact: true });
  const cancel = modal.getByRole("button", { name: "取消", exact: true });
  const confirm = page.locator(".ant-popconfirm:visible");
  const selectType = async (label: "IP" | "域名") => {
    await modal.locator(".ant-table .ant-select").click();
    await page
      .locator(".ant-select-dropdown:visible .ant-select-item-option-content")
      .filter({ hasText: label === "IP" ? /^IP$/ : /^域名$/ })
      .click();
    await expect(page.locator(".ant-select-dropdown:visible")).toHaveCount(0);
  };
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
    await page.getByRole("combobox", { name: "分类", exact: true }).click();
    await page.getByRole("option", { name: "沙箱管理", exact: true }).click();
    await expect(filter).toHaveCount(0);
    await expect(configure).toBeVisible();
    expect(reads).toEqual([]);
    await configure.click();
    await expect(modal).toContainText("名单为空时，沙箱无法联网。");
    await expect(modal.getByText("添加地址")).toBeVisible();
    await expect(edit).toHaveCount(10);
    expect(reads).toEqual(["page=1&page_size=10"]);
    await expect(editor).toHaveCount(0);
    await expect(modal.getByText("node11.example.com")).toHaveCount(0);
    await modal.locator(".ant-pagination-item-2").click();
    await expect(modal.getByText("node11.example.com")).toBeVisible();
    expect(reads).toContain("page=2&page_size=10");
    await modal.locator(".ant-pagination-item-1").click();
    await expect(edit).toHaveCount(10);
    applied = false;
    await expect(modal.getByText("待生效")).toBeVisible();
    applied = true;
    await expect(modal.getByText("待生效")).toHaveCount(0);
  });
  await contract.step(steps[1], async () => {
    await edit.first().click();
    await expect(editor).toHaveCount(1);
    await expect(edit.first()).toBeDisabled();
    await selectType("IP");
    await expect(modal.getByText("请输入正确的IP！")).toBeVisible();
    await expect(editor).toHaveValue("api.example.com");
    await selectType("域名");
    await expect(modal.getByText("请输入正确的IP！")).toHaveCount(0);
    const up = modal.getByRole("button", { name: "Increase Value" });
    const down = modal.getByRole("button", { name: "Decrease Value" });
    await up.click();
    await expect(port).toHaveValue("444");
    await down.click();
    await expect(port).toHaveValue("443");
    await port.fill("1");
    await expect(down).toBeDisabled();
    await port.fill("65535");
    await expect(up).toBeDisabled();
    await expect(modal.getByText("8080")).toBeVisible();
    const top = await port.evaluate((el) => el.getBoundingClientRect().top);
    await editor.fill("invalid");
    await port.fill("");
    await modal.getByRole("button", { name: "保存", exact: true }).click();
    await expect(modal.getByText("请输入正确的域名！")).toBeVisible();
    await expect(modal.getByText("请输入正确的端口！")).toBeVisible();
    await expect(port).toHaveValue("");
    await expect
      .poll(() => port.evaluate((el) => el.getBoundingClientRect().top))
      .toBe(top);
    await cancel.click();
    await edit.nth(1).click();
    await selectType("域名");
    await expect(modal.getByText("请输入正确的域名！")).toBeVisible();
    await selectType("IP");
    await expect(modal.getByText("请输入正确的域名！")).toHaveCount(0);
    await editor.fill("10.20.30.400");
    await expect(modal.getByText("请输入正确的IP！")).toBeVisible();
    expect(writes).toHaveLength(0);
  });
  await contract.step(steps[2], async () => {
    await cancel.click();
    await expect(modal.getByText("10.20.30.40")).toBeVisible();
    await modal.getByText("清空名单").click();
    await expect(confirm).toContainText("清空后");
    await confirm.getByText(/^取\s*消$/).click();
    await expect(confirm).toHaveCount(0);
    const remove = modal
      .getByRole("button", { name: "删除", exact: true })
      .first();
    const gap =
      (await remove.boundingBox())!.x -
      (await edit.first().boundingBox())!.x -
      (await edit.first().boundingBox())!.width;
    expect(gap).toBeGreaterThanOrEqual(20);
    await remove.click();
    await expect(confirm).toContainText("api.example.com");
    expect(writes).toHaveLength(0);
    await confirm.getByText(/^删\s*除$/).click();
    await expect(modal.getByText("待生效")).toBeVisible();
    await expect(modal.getByText("api.example.com")).toHaveCount(0);
    await expect(modal.getByText("node11.example.com")).toBeVisible();
    applied = true;
  });
  await contract.assertion(assertions[0], async () => {
    await expect(filter).toHaveCount(0);
    expect(otherWrites).toHaveLength(0);
  });
  await contract.assertion(assertions[1], async () => {
    expect(writes).toEqual([
      { expected_version: 3, action: "delete", index: 0 },
    ]);
    await expect(modal.getByText("待生效")).toHaveCount(0);
    await expect(modal).not.toContainText(/已保存版本|已生效版本/);
    await modal.getByText(/^关\s*闭$/).click();
    await expect(configure).toBeEnabled();
  });
});
