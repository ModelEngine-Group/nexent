// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { ResourcePage } from "../../infra/automation/d4/pages/resource.page";
import { journey } from "../../infra/automation/d4/runner/journey";
import { runToken } from "../../infra/automation/d4/runner/runtime-config";
import { loginCurrent } from "../../infra/automation/d4/runner/sessions";

const caseId = "INVITATION-EXPIRY-D4-001";
const datePlaceholder = "邀请码到期时间（选填）";

journey(caseId, async ({ page, contract, expect }) => {
  const resource = new ResourcePage(page);
  const code = `EXPIRY${runToken(caseId).toUpperCase()}`;
  const row = page.getByRole("row").filter({
    has: page.getByText(code, { exact: true }),
  });
  const editor = page.getByRole("dialog", { name: "编辑邀请码" });
  const date = editor.getByPlaceholder(datePlaceholder);
  let tenantName: string | undefined;
  let invitationUrl: string | undefined;

  contract.deferCleanup(async () => {
    if (invitationUrl) {
      await resource.open();
      await resource.ensureCurrentTenant(tenantName);
      await resource.deleteInvitation(code);
      expect((await page.request.get(invitationUrl)).status()).toBe(404);
    }
  });

  await contract.precondition("PRE-01", async () => {
    await loginCurrent(page, "tenant_a_admin");
    const currentUser = await page.request.get("/api/user/current_user_info");
    expect(currentUser.ok()).toBe(true);
    const { data } = await currentUser.json();
    tenantName = data.user?.tenant_name || data.tenant_name;
    await resource.open();
    await resource.ensureCurrentTenant(tenantName);
    await resource.openTab("邀请码");
    return "Tenant administrator opened the invitation list.";
  });

  await contract.step("STEP-01", async () => {
    await page.getByRole("button", { name: "创建邀请码" }).click();
    const creation = page.getByRole("dialog", { name: "创建邀请码" });
    await creation.getByPlaceholder("请输入邀请码").fill(code);
    const expiryInput = creation.getByPlaceholder(datePlaceholder);
    await expiryInput.fill("2099-01-02");
    await expiryInput.press("Enter");
    await expect(expiryInput).toHaveValue("2099-01-02");
    const createResponse = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        new URL(response.url()).pathname.endsWith("/invitations")
    );
    await creation.getByRole("button", { name: /确\s*定/ }).click();
    const created = await createResponse;
    expect(created.status()).toBe(201);
    invitationUrl = `${created.url()}/${code}`;
    await expect(row).toBeVisible();
    await row.getByRole("button", { name: "编辑" }).click();
    await expect(date).toHaveValue("2099-01-02");
    return "The edit dialog shows the saved expiry date.";
  });

  await contract.step("STEP-02", async () => {
    await date.hover();
    await editor.getByRole("button", { name: /^(清除|Clear)$/ }).click();
    await expect(date).toHaveValue("");
    const updateResponse = page.waitForResponse(
      (response) =>
        response.request().method() === "PUT" &&
        response.url() === invitationUrl
    );
    await editor.getByRole("button", { name: /确\s*定/ }).click();
    expect((await updateResponse).status()).toBe(200);
    await expect(editor).toBeHidden();
    await expect(row.getByText("永久有效", { exact: true })).toBeVisible();
    await expect(row.getByText("可用", { exact: true })).toBeVisible();
    return "The saved invitation appears without an expiry date and stays available.";
  });

  await contract.step("STEP-03", async () => {
    await page.reload({ waitUntil: "domcontentloaded" });
    await resource.ensureCurrentTenant(tenantName);
    await resource.openTab("邀请码");
    await expect(row.getByText("永久有效", { exact: true })).toBeVisible();
    await row.getByRole("button", { name: "编辑" }).click();
    await expect(date).toHaveValue("");
    return "The invitation list and editor show the saved value after reload.";
  });

  await contract.assertion("ASSERT-01", async () => {
    await expect(date).toHaveValue("");
    return "The original invitation still has no expiry date after reopening.";
  });
});
