// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { join } from "node:path";
import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";

journey("KB-FILE-POLLING-D4-001", async (context) => {
  const { page, expect, contract } = context;
  const baseUrl = process.env.NEXENT_BASE_URL ?? "http://localhost:3000";
  const name = "产品发布文档";
  const filename = "release-notes.txt";
  const file = { file_id: "release-notes", object_name: "knowledge_base/" + filename };
  const content = Buffer.from("Release notes for the December update.");
  const uploadedAt = Date.now();
  const model = { name: "bge-m3", displayName: "bge-m3" };
  const kb = {
    name: "kb-release", display_name: name, knowledge_id: 17,
    embedding_model_name: model.displayName, permission: "CREATOR",
  };
  const user = {
    user_id: "editor", tenant_id: "demo", user_email: "editor@example.test",
    user_role: "ADMIN", roles: ["ADMIN"], auth_provider: "local", group_ids: [],
    permissions: [], accessiblePages: ["/knowledges", "/agents"],
  };
  const writes: string[] = [];
  let status = "WAIT_FOR_PROCESSING";
  let reads = 0;
  let submitted = false;
  const card = page.getByRole("heading", { name, exact: true });
  const row = page.getByRole("row").filter({ hasText: filename });
  const nav = page.getByRole("navigation");
  const capture = (stage: string) => page.screenshot({
    path: join(contract.caseDir, stage + ".png"), animations: "disabled",
  });

  await executeFixedScenario(context, {
    preconditions: [async () => {
      await page.setViewportSize({ width: 1680, height: 960 });
      await page.context().addCookies([{
        name: "nexent_token_expires_at", value: String(Math.floor(Date.now() / 1000) + 3600), url: baseUrl,
      }]);
      contract.deferCleanup(async () => {
        await page.goto("about:blank");
        await page.unrouteAll({ behavior: "wait" });
        await page.context().clearCookies();
      });
      await page.route("**/api/**", async route => {
        const request = route.request();
        const { pathname, searchParams } = new URL(request.url());
        const reply = (json: unknown, code = 200) => route.fulfill({ status: code, json });
        switch (pathname) {
          case "/api/web_branding/assets/modelengine-logo.png":
            return route.fulfill({ path: join(process.env.NEXENT_REPO!, "frontend/public/modelengine-logo.png") });
          case "/api/tenant_config/deployment_version":
            return reply({ status: "success", deployment_version: "standard", enable_aidp_knowledge: false });
          case "/api/user/current_user_info": return reply({ data: { user } });
          case "/api/config/load_config": return reply({ config: { app: {}, models: { embedding: model } } });
          case "/api/model/llm_list":
            return reply({ data: [{ model_id: 2, model_name: "Qwen3-8B", connect_status: "available" }] });
          case "/api/summary/kb-release/summary": return reply({ status: "success", summary: "" });
          case "/api/memory/config/load": return reply({ MEMORY_SWITCH: "N" });
          case "/api/groups/list": return reply({ data: [], total: 0 });
          case "/api/tag-libraries/documents/batch-status":
          case "/api/tag-libraries": return reply([]);
          case "/api/agent/list/page": return reply({ items: [], pagination: { page: 1, total: 0, total_pages: 0 } });
          case "/api/indices/health": return reply({ status: "healthy", elasticsearch: "connected" });
          case "/api/indices":
            if (searchParams.has("deletion_status_only")) return reply({ deletions: [] });
            return reply({ indices: [kb.name], indices_info: [kb], count: 1, total: 1 });
          case "/api/indices/summary_frequency_options":
            return reply({ options: [{ value: "disabled", label: "关闭" }] });
          case "/api/indices/catalog/statistics":
            return reply({ items: [{ knowledge_id: kb.knowledge_id, stats: { base_info: {
              doc_count: Number(submitted), chunk_count: Number(status === "COMPLETED"), creation_date: uploadedAt,
            } } }] });
          case "/api/file/upload":
            writes.push(pathname);
            return reply({ uploaded_file_paths: [file.object_name], uploaded_filenames: [filename], file_records: [file] });
          case "/api/file/process":
            writes.push(pathname);
            const body = request.postDataJSON();
            submitted = body.index_name === kb.name && body.files[0].file_id === file.file_id;
            return reply({ process_tasks: { task_id: "parse-1" } }, 201);
          case "/api/indices/kb-release/files":
            reads++;
            return reply({ status: "success", files: submitted ? [{
              file: filename, file_id: file.file_id, path_or_url: file.object_name, file_size: content.length,
              status, latest_task_id: "parse-1", chunk_count: status === "COMPLETED" ? 1 : 0,
              create_time: uploadedAt,
            }] : [] });
          default: return reply({});
        }
      });
      await page.goto(baseUrl + "/zh/knowledges");
      await expect(card).toBeVisible();
      return "Local catalog opened with a controlled file list";
    }],
    steps: [
      async () => {
        await card.click();
        await page.locator('input[type="file"]').first().setInputFiles({ name: filename, mimeType: "text/plain", buffer: content });
        await expect(row).toContainText("等待解析");
        return "File submitted and pending";
      },
      async () => {
        await page.getByRole("button", { name: "返回知识库", exact: true }).click();
        await expect(card).toBeVisible();
        await nav.getByRole("button", { name: "智能体配置", exact: true }).click();
        await expect(page).toHaveURL(/\/zh\/agents$/);
        await expect(card).toHaveCount(0);
        await nav.getByRole("button", { name: "知识库配置", exact: true }).click();
        // Move off the hover rail before opening the first card.
        await page.mouse.move(600, 300);
        await card.click();
        await expect(row).toContainText("等待解析");
        await capture("reopened");
        return "Reopened the same pending file after changing modules";
      },
      async () => {
        status = "PROCESSING";
        await expect(row).toContainText("解析中", { timeout: 10_000 });
        await capture("processing");
        status = "COMPLETED";
        await expect(row).toContainText("已就绪", { timeout: 10_000 });
        return "Observed processing and completion without a manual refresh";
      },
    ],
    assertions: [
      async () => {
        await expect(row).toContainText("已就绪");
        return "The original file is ready";
      },
      async () => {
        const finalReads = reads;
        // Observe a full polling period after the terminal response.
        await page.waitForTimeout(3500);
        expect(reads).toBe(finalReads);
        expect(writes).toEqual(["/api/file/upload", "/api/file/process"]);
        await capture("ready");
        return "One upload, one submission and no reads after completion";
      },
    ],
  });
});
