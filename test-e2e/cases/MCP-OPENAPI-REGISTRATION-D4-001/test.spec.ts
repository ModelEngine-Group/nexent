// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { McpPage } from "../../infra/automation/d4/pages/mcp.page";
import { journey } from "../../infra/automation/d4/runner/journey";
import { runToken } from "../../infra/automation/d4/runner/runtime-config";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import { loginCurrent } from "../../infra/automation/d4/runner/sessions";

const caseId = "MCP-OPENAPI-REGISTRATION-D4-001";

journey(caseId, async (context) => {
  const { page, contract, expect } = context;
  const name = `mcp-api-${runToken(caseId)}`;
  const url = `https://${name}.example.invalid`;
  const config = '{"openapi":"3.0.3","foo":"bar"}';
  const dialog = page.getByRole("dialog").filter({ hasText: "添加MCP" });
  const nameInput = dialog.getByPlaceholder("请输入MCP名称");
  const address = dialog.getByPlaceholder("请输入服务地址");
  const json = dialog.getByPlaceholder("请输入OpenAPI JSON配置");

  async function lookup(includeConfig = false) {
    const [mcp, api] = await Promise.all([
      page.request.get("/api/mcp/list"),
      page.request.get("/api/tool/openapi_services"),
    ]);
    expect(mcp.status()).toBe(200);
    expect(api.status()).toBe(200);
    const services: { remote_mcp_server_name: string; mcp_id: number; config_json: unknown }[] =
      (await mcp.json()).remote_mcp_server_list;
    const imports: { mcp_service_name: string; openapi_json: unknown }[] = (await api.json()).data;
    // API deletion currently retires tools under the shared outer-apis usage.
    // Never start the case or run its cleanup alongside another API service.
    const anotherAPI = imports.some((row) => row.mcp_service_name !== name) ||
      services.some((row) => row.remote_mcp_server_name !== name &&
        row.config_json !== null && typeof row.config_json === "object" && "openapi" in row.config_json);
    expect(anotherAPI, "Use an isolated test tenant without other API services").toBe(false);
    return {
      ids: services.filter((row) => row.remote_mcp_server_name === name).map((row) => row.mcp_id),
      imported: imports.some((row) => row.mcp_service_name === name),
      ...(includeConfig && {
        saved: services.find((row) => row.remote_mcp_server_name === name)?.config_json,
        registered: imports.find((row) => row.mcp_service_name === name)?.openapi_json,
      }),
    };
  }

  const absent = { ids: [], imported: false };
  let afterRejectedAdd: Awaited<ReturnType<typeof lookup>>;
  let previous: Awaited<ReturnType<typeof lookup>>;
  await executeFixedScenario(context, {
    preconditions: [
      async () => {
        await loginCurrent(page, "tenant_a_admin");
        await new McpPage(page).openMine();
      },
    ],
    steps: [
      async () => {
        expect(await lookup()).toEqual(absent);
        await page.getByRole("button", { name: "添加MCP服务" }).click();
        await dialog.getByText("通过API添加", { exact: true }).click();
        await nameInput.fill(name);
        await dialog.getByPlaceholder("服务描述").fill(name);
        await address.fill(url);
        await json.fill(config);
        await expect(json).toHaveValue(config);
      },
      async () => {
        await dialog.getByRole("button", { name: "下一步" }).click();
        // The name was unused in both lists before this submission. A broken
        // implementation can leave either record, even on a non-2xx response.
        contract.deferCleanup(async () => {
          for (const id of (await lookup()).ids) {
            expect(Number.isSafeInteger(id) && id > 0).toBe(true);
            expect((await page.request.delete(`/api/mcp/${id}`)).ok()).toBe(true);
          }
          if ((await lookup()).imported) {
            expect((await page.request.delete(`/api/tool/openapi_service/${name}`)).ok()).toBe(true);
          }
          expect(await lookup()).toEqual(absent);
        });
        const [response] = await Promise.all([
          page.waitForResponse((r) => r.request().method() === "POST" &&
            new URL(r.url()).pathname === "/api/mcp/add"),
          dialog.getByRole("button", { name: /^确\s*定$/ }).click(),
        ]);
        const payload = response.request().postDataJSON();
        expect(payload.name).toBe(name);
        expect(payload.config_json).toEqual(JSON.parse(config));
        expect(response.status()).toBe(400);
        expect((await response.json()).message).toBe("OpenAPI service registration failed");
      },
      async () => {
        await expect(page.getByText("OpenAPI 服务注册失败，请检查 OpenAPI JSON 配置后重试", {
          exact: true,
        })).toBeVisible();
        await expect(dialog).toBeVisible();
        await dialog.getByRole("button", { name: /^返\s*回$/ }).click();
        afterRejectedAdd = await lookup();
        expect(afterRejectedAdd).toEqual(absent);
      },
      async () => {
        const valid = {
          openapi: "3.0.3",
          info: { title: "Registration test", version: "1" },
          paths: { "/ping": { get: { operationId: "ping", responses: { "200": { description: "OK" } } } } },
        };
        const data = { name, server_url: url, description: name, config_json: valid };
        const added = await page.request.post("/api/mcp/add", { data });
        expect(added.status()).toBe(200);
        const id = (await added.json()).mcp_id;
        expect(Number.isSafeInteger(id) && id > 0).toBe(true);
        previous = await lookup(true);
        expect(previous).toMatchObject({ ids: [id], saved: valid, registered: valid });
        const rejected = await page.request.put("/api/mcp/update", {
          data: { ...data, mcp_id: id, config_json: JSON.parse(config) },
        });
        expect(rejected.status()).toBe(400);
        expect((await rejected.json()).message).toBe("OpenAPI service registration failed");
      },
    ],
    assertions: [
      async () => {
        await expect(nameInput).toHaveValue(name);
        await expect(address).toHaveValue(url);
        await expect(json).toHaveValue(config);
        await expect(json).toBeEditable();
      },
      async () => {
        expect(afterRejectedAdd).toEqual(absent);
      },
      async () => {
        expect(await lookup(true)).toEqual(previous);
      },
    ],
  });
});
