// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { ChatPage } from "../../infra/automation/d4/pages/chat.page";
import { FixtureUnavailableError, journey, observeAgentRunBodies, readFixtureConfig } from "../../infra/automation/d4/runner/journey";
import { deploymentCoreSwitch } from "../../infra/automation/d4/runner/deployment-core";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, renameSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createHash } from "node:crypto";
import type { Request } from "playwright/test";

journey("JIUWEN-REAL-UI-D4-001", async ({ page, contract, expect }) => {
  const input = readFixtureConfig("NEXENT_REAL_UI_CONFIG");
  const base = process.env.NEXENT_BASE_URL || "http://127.0.0.1:3000";
  const deployment = deploymentCoreSwitch(page, base);
  const campaign = process.env.NEXENT_CORE_CAMPAIGN;
  const phase = process.env.NEXENT_CORE_PHASE;
  if (!campaign || !deployment.core || !phase) {
    throw new FixtureUnavailableError("Run this case through the managed dual Core campaign.");
  }
  const checkpointDir = join(campaign, "core-state");
  const backup = join(checkpointDir, "real-ui-clone.json");
  const checkpoint = join(checkpointDir, "JIUWEN-REAL-UI-D4-001.json");
  const prior = phase === "local" || !existsSync(checkpoint) ? null : JSON.parse(readFileSync(checkpoint, "utf8"));
  const requiredPrevious = phase === "jiuwen" ? "local" : "jiuwen";
  if (phase !== "local" && (prior?.phase !== requiredPrevious || !Number.isInteger(prior.conversation) || prior.conversation <= 0)) {
    throw new FixtureUnavailableError("The preceding deployment phase did not provide an owned conversation checkpoint.");
  }
  const readRunBody = await observeAgentRunBodies(page);
  const localState = join(contract.caseDir, "private-state.json");
  const localImage = join(contract.caseDir, "reference.jpg");
  const docker = (...args: string[]) => {
    try { return execFileSync("docker", args, { encoding: "utf8", timeout: 120000, stdio: ["ignore", "pipe", "pipe"] }); }
    catch (error) {
      const failure = String((error as any).stdout || "").split(/\r?\n/).find(line => line.startsWith("FIXTURE_FAILURE="));
      throw new Error(failure || "Owned fixture command failed; no successful execution is inferred");
    }
  };
  let container = deployment.fixtureContainer;
  let workspace = "/mnt/nexent";
  if (input.managed_fixture) {
    const fixture = input.managed_fixture;
    const baseOrigin = new URL(base);
    if (!["127.0.0.1", "localhost"].includes(baseOrigin.hostname)
        || fixture.base_url !== baseOrigin.origin
        || typeof fixture.project !== "string" || !/^[a-z0-9][a-z0-9_-]+$/.test(fixture.project)
        || fixture.container !== fixture.project + "-nexent-management"
        || typeof fixture.directory !== "string" || !/^\/[a-zA-Z0-9_-]+(?:\/[a-zA-Z0-9_-]+)*$/.test(fixture.directory)) {
      throw new FixtureUnavailableError("Bind the managed fixture to a private loopback Compose deployment.");
    }
    const labels = JSON.parse(docker("inspect", "--format", "{{json .Config.Labels}}", fixture.container));
    const mounts = JSON.parse(docker("inspect", "--format", "{{json .Mounts}}", fixture.container));
    if (labels["com.docker.compose.project"] !== fixture.project
        || labels["com.docker.compose.service"] !== "nexent-management"
        || !mounts.some((mount: { Type: string; Destination: string; RW: boolean }) =>
          mount.Type === "volume" && mount.Destination === fixture.directory && mount.RW)) {
      throw new FixtureUnavailableError("Use the private Management container with a persistent writable fixture volume.");
    }
    container = fixture.container;
    workspace = fixture.directory;
  }
  const unique = createHash("sha256").update(campaign).digest("hex").slice(0, 24);
  const remoteDirectory = `${workspace}/.nexent-e2e-core-${unique}`;
  const target = `${remoteDirectory}/nexent_real_ui`;
  const fixture = (mode: string, ...args: string[]) => {
    const output = docker("exec", "-e", "PYTHONPATH=/opt:/opt/backend", "-w", "/opt/backend", container,
      "/opt/backend/.venv/bin/python", target + ".py", mode, target + ".json", ...args);
    return JSON.parse(output.trim().split(/\r?\n/).at(-1)!);
  };
  const source = join(process.env.NEXENT_REPO!, "test-e2e/cases/JIUWEN-REAL-UI-D4-001/fixture.py");
  docker("exec", container, "install", "-d", "-m", "700", remoteDirectory);
  docker("cp", source, container + ":" + target + ".py");
  const outcomes: Record<string, unknown>[] = prior?.outcomes ?? [];
  let state: any;
  let conversation = prior?.conversation ?? 0;
  let runCount = prior?.runCount ?? 0;
  let historyAfterSwitch = Boolean(prior);
  let cmEnabled = prior?.cmEnabled ?? false;
  let referenceCapacity: any = prior?.referenceCapacity;
  let previous: any[] = prior?.previous ?? [];
  const imageViews: any[] = prior?.imageViews ?? [];
  let carry = false;
  const marker = "FILE_UI_" + unique;
  const save = () => writeFileSync(join(contract.caseDir, "real-outcomes.json"), JSON.stringify({ profile: "real_smoke", marker, outcomes }, null, 2));
  page.on("request", request => { if (request.method() === "POST" && new URL(request.url()).pathname === "/api/agent/run") runCount++; });
  contract.deferCleanup(async () => {
    try {
      if (carry) {
        mkdirSync(checkpointDir, { recursive: true, mode: 0o700 });
        // Management can be recreated during the switch. Never persist session credentials.
        docker("cp", container + ":" + target + ".json", localState);
        const snapshot = JSON.parse(readFileSync(localState, "utf8"));
        delete snapshot.access_token;
        delete snapshot.expires_at;
        writeFileSync(backup + ".tmp", JSON.stringify(snapshot), { mode: 0o600 });
        renameSync(backup + ".tmp", backup);
        writeFileSync(checkpoint + ".tmp", JSON.stringify({
          phase, conversation, runCount, cmEnabled, referenceCapacity, previous, imageViews, outcomes,
        }), { mode: 0o600 });
        renameSync(checkpoint + ".tmp", checkpoint);
      } else {
        const cleaned = fixture("cleanup");
        if (existsSync(backup)) unlinkSync(backup);
        outcomes.push(cleaned); save();
        expect(cleaned.cleanup).toBe(true); expect(cleaned.source_unchanged).toBe(true);
        docker("exec", container, "rm", "--", target + ".py");
        docker("exec", container, "rmdir", "--", remoteDirectory);
        if (existsSync(checkpoint)) unlinkSync(checkpoint);
      }
    } finally {
      for (const path of [localState, localImage]) if (existsSync(path)) unlinkSync(path);
    }
  });
  const preconditions = contract.expectedIds("preconditions");
  await contract.precondition(preconditions[0], async () => {
    if (!prior) {
      const setup = fixture("setup-with-child", String(input.source_agent_id), input.user_id,
        String(input.source_message_id), "10");
      outcomes.push(setup); save();
    } else {
      fixture("refresh-session", "restore-image");
    }
    docker("cp", container + ":" + target + ".json", localState);
    state = JSON.parse(readFileSync(localState, "utf8"));
    docker("cp", container + ":" + state.image_path, localImage);
    await page.context().addCookies([
      { name: "nexent_access_token", value: state.access_token, url: base, httpOnly: true, sameSite: "Lax", expires: state.expires_at },
      { name: "nexent_token_expires_at", value: String(state.expires_at), url: base, sameSite: "Lax", expires: state.expires_at },
    ]);
    await deployment.select(deployment.core!);
    expect(state.copied_fields.enable_context_manager).toBe(cmEnabled);
    return "Authenticated Core, owned assistant, context settings and reference image are verified.";
  });
  const roots = () => page.locator('[data-slot="aui_assistant-message-root"]');
  const verifyContextMetrics = async (row: ReturnType<typeof roots>) => {
    const usage = row.getByTestId("turn-metrics");
    await expect(usage).toContainText(/上下文 \d+%/);
    await usage.click();
    await expect(usage).toHaveAttribute("aria-describedby", /^\S+$/);
    const description = await usage.getAttribute("aria-describedby");
    const details = page.locator(`[role="tooltip"][id=${JSON.stringify(description)}]`);
    await expect(details).toContainText("会话上下文");
    const window = new Intl.NumberFormat("zh", {
      notation: "compact",
      maximumFractionDigits: 1,
    }).format(referenceCapacity.window);
    await expect(details).toContainText(`/ ${window} tokens`);
    await usage.click();
  };
  const openHistory = async (count: number) => {
    const before = runCount;
    const query = conversation ? "thread_id=" + conversation : "agent_id=" + state.agent_id;
    const loadHistory = async () => {
      await page.goto(`${base}/zh/newchat?${query}`);
      await expect(page.getByRole("textbox").last()).toBeVisible();
      if (count) await expect(roots()).toHaveCount(count);
    };
    const allowNetworkRecovery = historyAfterSwitch && count > 0;
    historyAfterSwitch = false;
    let networkChanged = false;
    const recordNetworkChange = (request: Request) => {
      if (request.method() === "GET" && new URL(request.url()).pathname === `/api/conversation/${conversation}` &&
          request.failure()?.errorText === "net::ERR_NETWORK_CHANGED") networkChanged = true;
    };
    if (allowNetworkRecovery) page.on("requestfailed", recordNetworkChange);
    try {
      await loadHistory();
    } catch (error) {
      if (!networkChanged) throw error;
      outcomes.push({ kind: "history_retry", reason: "net::ERR_NETWORK_CHANGED" });
      save();
      await loadHistory();
    } finally {
      page.off("requestfailed", recordNetworkChange);
    }
    if (count) {
      for (const card of await roots().locator(".aui-reasoning-root").all())
        await expect(card).not.toContainText(/"type"\s*:\s*"step_count"/);
    }
    expect(runCount).toBe(before);
  };
  const openProcess = async (row: any) => {
    for (const button of await row.getByRole("button", { name: /^\d+ tool calls?$/ }).all())
      if (await button.getAttribute("data-state") === "closed") await button.click();
    const closed = row.locator('.aui-reasoning-root button[data-state="closed"]');
    for (let count = await closed.count(); count > 0; count--) await closed.first().click();
  };
  const finalTexts = (row: any) => row.locator(".aui-md").evaluateAll((nodes: Element[]) => nodes
    .filter(node => !node.closest(".aui-reasoning-root") && !node.closest("[data-subagent-run-id]"))
    .map(node => (node as HTMLElement).innerText));
  const renderedFinal = async (row: any) => {
    await expect.poll(async () => (await finalTexts(row)).some(text =>
      text.includes(marker) && text.includes(input.expected_fact))).toBe(true);
    const texts = await finalTexts(row);
    expect(texts).toHaveLength(1);
    expect(texts[0]).not.toMatch(/completed_action_history|historical_attachments|<\/?final_answer\b|MODEL_PRIVATE_HISTORY/);
    return texts;
  };
  const send = async (core: string, upload: boolean, query: string, document = false) => {
    await new ChatPage(page).selectBoundModel(Number(state.model));
    if (upload) {
      const uploadButton = page.getByRole("button", { name: /^(添加附件|上传文件|上传附件)$/ }).first();
      if (!await uploadButton.isVisible()) await page.getByRole("button", { name: "添加", exact: true }).click();
      await expect(uploadButton).toBeVisible();
      const [chooser] = await Promise.all([page.waitForEvent("filechooser"), uploadButton.click()]);
      await chooser.setFiles(localImage);
      await expect(page.getByText("reference.jpg", { exact: true }).first()).toBeVisible();
    }
    await page.getByRole("textbox").last().fill(query);
    const wire = page.waitForResponse(response => response.request().method() === "POST" && new URL(response.url()).pathname === "/api/agent/run", { timeout: 30000 });
    await page.getByRole("button", { name: "发送", exact: true }).click();
    const response = await wire;
    expect(response.status()).toBe(200);
    const request = response.request().postDataJSON();
    expect(request.agent_id).toBe(state.agent_id);
    expect(request.agent_core).toBeUndefined();
    conversation = request.conversation_id ?? Number(response.headers()["conversation_id"]);
    expect(conversation).toBeGreaterThan(0);
    expect((request.minio_files || []).length).toBeGreaterThanOrEqual(upload ? 1 : 0);
    const events = (await readRunBody()).split(/\r?\n/)
      .filter(line => line.startsWith("data:") && line.slice(5).trim() !== "[DONE]").map(line => JSON.parse(line.slice(5).trim()));
    expect(events.filter(e => e.type === "error")).toEqual([]);
    const capacityEvents = events
      .filter(e => e.type === "token_count" && !e.invocation_id && (e.depth ?? 0) === 0)
      .map(e => JSON.parse(e.content));
    expect(capacityEvents.length).toBeGreaterThan(0);
    for (const capacity of capacityEvents) {
      expect(capacity.context_window_tokens).toBeGreaterThan(0);
      expect(capacity.token_threshold).toBeGreaterThan(0);
      expect(capacity.effective_input_limit_tokens).toBeGreaterThan(0);
      expect(capacity.context_processing_mode).toBe(cmEnabled ? "adaptive_compact" : "passthrough");
      const values = {window:capacity.context_window_tokens,threshold:capacity.token_threshold,input_limit:capacity.effective_input_limit_tokens};
      if (!referenceCapacity) referenceCapacity=values;
      expect(values).toEqual(referenceCapacity);
    }
    const calls = events.filter(e => e.type === "tool");
    const images = calls.filter(e => e.tool_name === "analyze_image");
    const complete = events.filter(e => e.type === "final_answer" && e.answer_phase === "complete" && !e.invocation_id);
    expect(complete).toHaveLength(1);
    const final = core === "jiuwen" ? complete[0].content : complete[0].reclassify_step
      ? events.filter(e => e.type === "model_output_thinking" && e.step_id === complete[0].step_id).map(e => e.content).join("")
      : events.filter(e => e.type === "final_answer" && e.answer_phase === "delta" && !e.invocation_id).map(e => e.content).join("") || complete[0].content;
    outcomes.push({ kind: "wire", core, image_calls: images.length, explicit_complete: true, final_length: final.length }); save();
    expect(final).toContain(marker);
    expect(final).toContain(input.expected_fact);
    if (upload) {
      expect(images).toHaveLength(1);
      const results = core === "jiuwen" ? events.filter(e => e.type === "execution_logs" && e.tool_call_id === images[0].tool_call_id)
        : events.filter(e => e.type === "execution_logs");
      expect(results.length).toBeGreaterThan(0);
      expect(results.some(e => e.is_error === true)).toBe(false);
      expect(JSON.stringify(results)).toContain(input.expected_fact);
    } else if (document) {
      expect(events.some(e => e.type === "subagent_start")).toBe(true);
      expect(final).toMatch(/s3:\/\/[^\s)]+\.docx/);
      expect(fixture("verify-docx", String(conversation), marker).downloaded_docx_verified).toBe(true);
    } else expect(calls.filter(e => !["final_answer", "search_memory"].includes(e.tool_name))).toHaveLength(0);
    expect(final).not.toMatch(/completed_action_history|historical_attachments|<\/?final_answer\b/);
    const number = outcomes.filter(e => e.kind === "turn").length + 1;
    await expect(roots()).toHaveCount(number, { timeout: 30000 });
    const row = roots().last();
    await expect(row.locator('[data-slot="aui_assistant-message-completion-indicator"]')).toBeVisible({ timeout: 30000 });
    await expect(page.locator("[data-runtime-output]")).toHaveCount(0);
    const texts = await renderedFinal(row);
    expect(texts).toHaveLength(1); expect(texts[0]).toContain(marker); expect(texts[0]).toContain(input.expected_fact);
    await verifyContextMetrics(row);
    if (upload) {
      await openProcess(row);
      const tool = row.getByRole("button", { name: /^Used tool: (?:图像理解|analyze_image)$/ });
      await expect(tool).toBeVisible();
      if (await tool.getAttribute("data-state") === "closed") await tool.click();
      await expect(tool.locator("..")).toContainText(input.expected_fact);
      imageViews.push({ core, reasoning: await row.locator(".aui-reasoning-root").count(), tool: await tool.count(), finals: texts.length });
    }
    let snapshot: any;
    await expect.poll(() => { snapshot = fixture("check", String(conversation)); return snapshot.messages.filter((m: any) => m.role === "assistant" && m.status === "completed").length; }, { timeout: 30000 }).toBe(number);
    expect(snapshot.core).toBe(core);
    expect(request.version_no).toBe(snapshot.version);
    expect(snapshot.messages.map((m: any) => m.index)).toEqual(Array.from({ length: number * 2 }, (_, i) => i));
    expect(snapshot.messages.slice(0, previous.length)).toEqual(previous); previous = snapshot.messages;
    outcomes.push({ kind: "turn", core, upload, version: snapshot.version, completed: true, marker_recalled: true, visual_fact: true,
      image_calls: images.length, business_tools: calls.map(e => e.tool_name).filter(n => n !== "final_answer"),
      message_count: snapshot.messages.length, final_length: final.length, original_rows_unchanged: true,
      cm_enabled:cmEnabled,capacity:referenceCapacity,usage_percentage:true });
    save();
  };
  const setCM = async (enabled: boolean) => {
    await page.goto(`${base}/zh/agents/${state.agent_id}`);
    const toggle=page.getByRole("switch",{name:"上下文自动压缩",exact:true});
    if (!await toggle.isVisible()) await page.getByText("高级设置",{exact:true}).click();
    await expect(toggle).toBeChecked({ checked: !enabled });
    const saved=page.waitForResponse(r=>r.request().method()==="POST"&&new URL(r.url()).pathname==="/api/agent/update"&&r.request().postDataJSON()?.enable_context_manager===enabled);
    await toggle.click();expect((await saved).status()).toBe(200);
    fixture("expect-cm",String(enabled));cmEnabled=enabled;
    const published=await page.request.post(`${base}/api/agent/${state.agent_id}/publish`,{data:{version_name:"Real-UI-CM-"+Date.now(),release_note:"Owned CM validation"}});
    expect(published.status()).toBe(200);
  };
  const follow = "只根据本会话之前已经完成的图片分析，衣服主要是什么颜色？同时原样回复先前的验收编号。只用已有历史结果，不要调用任何工具，也不要重新分析图片。";
  const steps = contract.expectedIds("steps");
  const [assertion] = contract.expectedIds("assertions");
  if (phase === "local") {
    await contract.step(steps[0], async () => {
      await openHistory(0);
      await send("smolagents", true, `请调用图片分析工具分析上传图片，说明人物衣服的主要颜色和画面内容。本会话验收编号是${marker}，请记住并在回答末尾原样带上编号。`);
      await openHistory(1); await send("smolagents", false, follow);
    });
    await contract.assertion(assertion, async () => {
      expect(runCount).toBe(2);
      expect(imageViews.map(view => view.core)).toEqual(["smolagents"]);
      expect(previous).toHaveLength(4);
    });
    carry = true;
    return;
  }
  if (phase === "jiuwen") {
    await contract.step(steps[0], async () => {
      await openHistory(2); await send("jiuwen", false, follow);
      await send("jiuwen", true, `这是新的图片分析任务，请调用图片分析工具分析本次新上传图片，说明人物衣服主要颜色和画面内容，回答末尾仍带上验收编号${marker}。`);
      await openHistory(4); await send("jiuwen", false, follow);
    });
    await contract.step(steps[1], async () => {
      await setCM(true); await openHistory(5); await send("jiuwen", false, follow);
      await openHistory(6);
      await send("jiuwen", false, `请调用文件生成子智能体，实际生成并上传 protocol_ui.docx，包含标题及一段正文，正文必须包含验收编号${marker}。最终回答提供文件链接、该验收编号和之前图片的衣服颜色，不要重新分析图片。`, true);
      await openHistory(7);
      await send("jiuwen", false, `只根据之前已完成的任务，回复生成的文档名称、图片衣服颜色和验收编号${marker}。不要调用任何工具或重新生成文件。`);
      await openHistory(8);
      await expect(roots().last()).toContainText("protocol_ui.docx");
      outcomes.push({kind:"document",actual_docx_verified:true,clean_history:true,no_followup_replay:true}); save();
    });
    await contract.assertion(assertion, async () => {
      expect(outcomes.filter(e => e.kind === "turn" && e.upload)).toHaveLength(2);
      expect(outcomes.some(e=>e.kind==="document"&&e.actual_docx_verified===true&&e.clean_history===true)).toBe(true);
      expect(runCount).toBe(8);
    });
    carry = true;
    return;
  }
  await contract.step(steps[0], async () => {
    await openHistory(8); await send("smolagents", false, follow);
    await setCM(false); await openHistory(9); await send("smolagents", false, follow);
    await openHistory(10);
    for (let index = 0; index < 10; index++) {
      const text = await renderedFinal(roots().nth(index));
      expect(text).toHaveLength(1); expect(text[0]).toContain(marker); expect(text[0]).toContain(input.expected_fact);
      await verifyContextMetrics(roots().nth(index));
    }
    const signatures = imageViews.map(({ reasoning, tool, finals }) => ({ process: reasoning > 0, tool, finals }));
    expect(signatures).toHaveLength(2); expect(signatures[0]).toEqual(signatures[1]);
    outcomes.push({ kind: "ui", common_components: true, image_views: imageViews, history_reload: true, run_count: runCount }); save();
  });
  await contract.assertion(assertion, async () => {
    expect(runCount).toBe(10);
    expect(previous).toHaveLength(20);
    await expect(page.locator("[data-runtime-output]")).toHaveCount(0);
  });
});
