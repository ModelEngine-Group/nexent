// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, type FileChooser, type Locator, type Page, type Request, type Response } from "playwright/test";
import { appendFileSync, mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { appPath } from "../runner/runtime-config";
import { registerReadyAsset, resolveReadyAsset } from "../runner/assets";

/** A path or a full setFiles payload (name/mimeType/buffer). */
type AttachmentPayload = string | Parameters<FileChooser["setFiles"]>[0];
type CompletionOptions = { confirmAbortedRunInHistory?: boolean };

class ChatCompletionTimeoutError extends Error {
  constructor(phase: string, timeout: number) {
    super(`Agent run ${phase} exceeded the ${timeout} ms completion budget`);
    this.name = "TimeoutError";
  }
}

export class ChatPage {
  private lastServerConversationId?: number;
  private stoppedConversationId?: number;
  private lastRunResponse?: Response;
  private lastRunConversationId?: number;
  private lastRunUserCount = 0;

  constructor(readonly page: Page) {}

  assistantMessages(): Locator {
    return this.page.locator("[data-slot='aui_assistant-message-root']");
  }

  userMessages(): Locator {
    return this.page.locator("[data-slot='aui_user-message-root']");
  }

  composerInput(): Locator {
    return this.page.locator("[data-workbench-composer], .aui-lexical-input");
  }

  async composerText(): Promise<string> {
    return this.composerInput().evaluate(element =>
      element instanceof HTMLTextAreaElement || element instanceof HTMLInputElement
        ? element.value : element.textContent ?? "");
  }

  activeThread(): Locator {
    return this.page.locator("[data-active='true']").filter({ has: this.page.locator("button") }).first();
  }

  async currentThreadTitle(): Promise<string> {
    // Resolve the owned server ID before reload; a title refresh can replace
    // the transient local sidebar item while the same conversation is open.
    const title = await this.persistedThreadTitle(this.currentConversationId());
    await expect(this.threadButton(title)).toHaveCount(1);
    await expect(this.threadButton(title)).toBeVisible();
    return title;
  }

  async openAgent(displayName: string): Promise<void> {
    await this.page.goto(appPath("/newchat"), { waitUntil: "domcontentloaded" });
    // Navigation can restore the previous Agent chat; open discovery explicitly.
    const search = this.page.getByPlaceholder("搜索智能体名称");
    const discovery = this.page.getByRole("button", { name: "发现智能体", exact: true });
    await expect(search.or(discovery)).toBeVisible();
    if (!(await search.isVisible())) await discovery.click();
    await this.selectAgent(displayName);
  }

  async openPreparedAgent(role: string, caseId: string): Promise<string> {
    const name = resolveReadyAsset("agents", `${role}_display_name`, caseId);
    const model = resolveReadyAsset("models", `${role}_model_display_name`, caseId);
    await this.openAgent(name);
    await this.selectModelByDisplayName(model);
    return name;
  }

  async selectAgent(displayName: string): Promise<void> {
    // The discover-agents landing search is 搜索智能体名称 now. The card's
    // accessible name mixes the agent name, description, tag and the
    // 更多操作 menu, so scope by the exact name text inside the card
    // instead of matching the first button whose name merely contains it.
    const search = this.page.getByPlaceholder("搜索智能体名称");
    await expect(search).toBeVisible();
    await search.fill(displayName);
    const card = this.page.locator("div[role='button']").filter({
      has: this.page.getByText(displayName, { exact: true }),
    });
    await expect(card).toHaveCount(1);
    await this.dismissMissingEmbeddingWarning();
    await card.click();
    // Landing selection is complete when the discover page is replaced by
    // the conversation view with a usable composer.
    await expect(this.page.getByRole("heading", { name: "发现智能体" })).toBeHidden();
    await expect(this.page.locator("[data-workbench-composer], .aui-lexical-input")).toBeVisible();
  }

  private async dismissMissingEmbeddingWarning(): Promise<void> {
    const warning = this.page.getByRole("dialog", { name: /Embedding model not configured|尚未配置向量模型/ });
    if (await warning.isVisible()) {
      await warning.getByRole("button", { name: /^(关闭|Close)$/, exact: true }).click();
      await expect(warning).toBeHidden();
    }
  }

  async selectBoundModel(modelId: number): Promise<void> {
    const response = await this.page.request.get(new URL("/api/model/list", this.page.url()).href);
    expect(response.ok()).toBe(true);
    const payload = await response.json();
    const model = payload.data.find((item: { model_id?: number; id?: number }) =>
      Number(item.model_id ?? item.id) === modelId,
    );
    expect(model?.display_name, `Fixture model ${modelId} must be listed for the actor`).toBeTruthy();
    await this.selectModelByDisplayName(model.display_name);
  }

  async selectModelByDisplayName(displayName: string): Promise<void> {
    const trigger = this.page.locator('[data-slot="model-selector-trigger"]');
    await expect(trigger).toBeVisible();
    if (await trigger.getByText(displayName, { exact: true }).isVisible()) return;
    await this.dismissMissingEmbeddingWarning();
    await trigger.click();
    await this.page.locator('[data-slot="model-selector-item"]')
      .filter({ has: this.page.getByText(displayName, { exact: true }) }).click();
    await expect(trigger.getByText(displayName, { exact: true })).toBeVisible();
  }

  async selectMode(mode: "规划" | "执行"): Promise<void> {
    const label = `${mode}模式`;
    const trigger = this.page.getByRole("button", { name: /^(规划|执行)模式$/, exact: true })
      .and(this.page.locator('button[aria-haspopup="dialog"]'));
    await expect(trigger).toBeVisible();
    if ((await trigger.innerText()).trim() !== label) {
      await trigger.click();
      await this.page.getByRole("dialog").getByRole("button", { name: label, exact: true }).click();
    }
    await expect(trigger).toHaveText(label);
  }

  /** Poll the composer until its text matches, for async transcription and streamed input. */
  async expectComposerText(pattern: string | RegExp, timeout = 30_000): Promise<void> {
    await expect.poll(async () => this.composerText(), { timeout }).toMatch(pattern);
  }

  async startMessage(prompt: string): Promise<Locator> {
    const before = await this.assistantMessages().count();
    const expectedUserCount = (await this.userMessages().count()) + 1;
    this.lastRunResponse = undefined;
    this.lastRunConversationId = undefined;
    const composer = this.composerInput();
    const started = Date.now();
    let response: Response;
    for (let attempt = 1; ; attempt += 1) {
      await composer.fill(prompt);
      const runResponse = this.page.waitForResponse(
        response => response.request().method() === "POST"
          && response.url().includes("/api/agent/run")
          && response.request().postDataJSON()?.query === prompt,
        { timeout: 120_000 },
      );
      await this.page.getByRole("button", { name: "发送", exact: true }).click();
      response = await runResponse;
      if (response.headers()["x-stream-status"] !== "conflict") break;
      const recoveringOwnedStop = this.stoppedConversationId !== undefined
        && Number(response.request().postDataJSON()?.conversation_id) === this.stoppedConversationId;
      const root = process.env.RESULT_DIR;
      if (root) {
        mkdirSync(join(root, "runtime"), { recursive: true });
        appendFileSync(join(root, "runtime/send-recovery.jsonl"), JSON.stringify({
          kind: "agent_run_conflict", after_owned_stop: recoveringOwnedStop,
          conversation_id: this.lastServerConversationId, attempt, elapsed_ms: Date.now() - started,
        }) + "\n");
      }
      // Stop publishes history before the physical worker releases its lease.
      // Only this explicit pre-admission rejection permits a bounded retry;
      // an accepted run or any other error is never resubmitted here.
      if (!recoveringOwnedStop || Date.now() - started >= 60_000) {
        const error = new Error("Previous owned run did not release its execution lease within the bounded Stop recovery window");
        error.name = "ProductFailure";
        throw error;
      }
      await expect(this.assistantMessages()).toHaveCount(before);
      await expect.poll(() => this.composerText()).toBe(prompt);
      await this.page.waitForTimeout(1000);
    }
    this.stoppedConversationId = undefined;
    if (!response.ok() || !(response.headers()["content-type"] || "").includes("text/event-stream")) {
      const error = new Error(`Agent run did not return an accepted SSE response: HTTP ${response.status()}`);
      error.name = "ProductFailure";
      throw error;
    }
    this.lastRunResponse = response;
    this.lastRunUserCount = expectedUserCount;
    const headers = await response.allHeaders();
    let rawConversationId = headers["conversation_id"];
    if (!rawConversationId) {
      const requestBody = response.request().postDataJSON() as { conversation_id?: number } | null;
      rawConversationId = requestBody?.conversation_id === undefined ? undefined : String(requestBody.conversation_id);
    }
    const conversationId = Number(rawConversationId);
    if (Number.isInteger(conversationId) && conversationId > 0) {
      this.lastRunConversationId = conversationId;
      this.lastServerConversationId = conversationId;
    }
    await expect(this.assistantMessages()).toHaveCount(before + 1, { timeout: 120_000 });
    return this.assistantMessages().nth(before);
  }

  currentConversationId(): number {
    if (!this.lastServerConversationId) {
      throw new Error("agent/run did not expose a valid conversation_id response header");
    }
    return this.lastServerConversationId;
  }

  registerOwnedConversation(caseId: string): number {
    const id = this.currentConversationId();
    registerReadyAsset("owned_conversations", String(id), String(id), caseId, {
      service: "config",
      identity: "tenant_a_admin",
      method: "DELETE",
      path: `/conversation/${id}`,
      allowed_statuses: [200, 404],
    });
    return id;
  }

  async readConversation(conversationId: number) {
    // Use the active browser origin so the frontend proxy receives the session cookie.
    return this.page.evaluate(async (id) => {
      const response = await fetch(`/api/conversation/${id}`);
      const payload = await response.json().catch(() => ({}));
      return { ok: response.ok, status: response.status, payload };
    }, conversationId);
  }

  async persistedThreadTitle(conversationId: number): Promise<string> {
    const { status, payload } = await this.readConversation(conversationId);
    expect(status).toBe(200);
    expect(payload.code).toBe(0);
    expect(Array.isArray(payload.data)).toBe(true);
    expect(payload.data).toHaveLength(1);
    const history = payload.data[0];
    expect(String(history.conversation_id)).toBe(String(conversationId));
    expect(typeof history.conversation_title).toBe("string");
    return history.conversation_title;
  }

  async deleteConversationById(conversationId: number): Promise<void> {
    const endpoint = new URL(`/api/conversation/${conversationId}`, this.page.url()).toString();
    const response = await this.page.request.delete(endpoint);
    if (!response.ok()) {
      throw new Error(`conversation ${conversationId} cleanup failed: HTTP ${response.status()}`);
    }
    const body = await response.json().catch(() => ({}));
    if (body?.code !== 0) {
      throw new Error(`conversation ${conversationId} cleanup failed: ${JSON.stringify(body)}`);
    }
  }

  async waitForCompletion(timeout = 300_000, options: CompletionOptions = {}): Promise<void> {
    // Wait for the SSE response body to end, not just for an early completion
    // badge: a new conversation can expose the stop-less placeholder before
    // the final answer has rendered.
    const deadline = performance.now() + timeout;
    const remaining = (phase: string): number => {
      const ms = Math.ceil(deadline - performance.now());
      if (ms <= 0) throw new ChatCompletionTimeoutError(phase, timeout);
      return ms;
    };
    const run = this.lastRunResponse;
    if (run) {
      const phase = "SSE response completion (/api/agent/run)";
      const request = run.request();
      let timer: ReturnType<typeof setTimeout> | undefined;
      let reportFailure!: (error: string) => void;
      const failed = new Promise<string>(resolve => { reportFailure = resolve; });
      const onFailed = (candidate: Request) => {
        if (candidate === request) reportFailure(candidate.failure()?.errorText ?? "request failed");
      };
      this.page.on("requestfailed", onFailed);
      try {
        // A short browser subscription can already be cancelled when this wait starts.
        if (request.failure()) onFailed(request);
        const expires = new Promise<never>((_, reject) => {
          timer = setTimeout(() => reject(new ChatCompletionTimeoutError(phase, timeout)), remaining(phase));
        });
        const failure = await Promise.race([failed, run.finished().then(error => error?.message), expires]);
        if (failure === "net::ERR_ABORTED" && options.confirmAbortedRunInHistory) {
          await this.confirmAbortedTurn(run, Math.min(30_000, remaining("persisted completion")));
          await expect(this.completionIndicator()).toBeVisible({ timeout: remaining("UI completion") });
        } else if (failure) {
          throw new Error(`Agent run SSE request failed: ${failure}`);
        }
      } finally {
        clearTimeout(timer);
        this.page.off("requestfailed", onFailed);
      }
    }
    const uiTimeout = () => remaining("UI completion");
    const last = this.assistantMessages().last();
    await expect(last).toContainText(/已完成|Completed|失败|Error/i, { timeout: uiTimeout() });
    await expect(this.stopControl()).toHaveCount(0, { timeout: uiTimeout() });
    await expect.poll(async () => (await last.innerText()).trim(), { timeout: uiTimeout() })
      .not.toMatch(/Thinking\.\.\.|思考中/);
  }

  private async confirmAbortedTurn(run: Response, timeout: number): Promise<void> {
    const conversationId = this.lastRunConversationId;
    if (conversationId === undefined) throw new Error("Cancelled SSE response did not identify its server conversation");
    const prompt: unknown = run.request().postDataJSON()?.query;
    let outcome: string | undefined;
    await expect.poll(async () => {
      const { ok, payload } = await this.readConversation(conversationId);
      const history = payload.data?.[0];
      if (!ok || payload.code !== 0 || String(history?.conversation_id) !== String(conversationId)
          || history.streaming_message?.status === "streaming" || !Array.isArray(history.message)) return "pending";
      const messages = history.message as Array<{ role: string; status?: string; message: unknown }>;
      if (messages.filter(message => message.role === "user").length !== this.lastRunUserCount) return "pending";
      const [user, assistant] = messages.slice(-2);
      if (user?.role !== "user" || user.message !== prompt || assistant?.role !== "assistant") return "pending";
      outcome = assistant.status;
      if (outcome === "completed") {
        const parts: unknown = typeof assistant.message === "string"
          ? JSON.parse(assistant.message) : assistant.message;
        if (!Array.isArray(parts) || !parts.some(part => part?.type === "final_answer"
            && typeof part.content === "string" && part.content.trim())) return "pending";
      }
      return outcome ?? "pending";
    }, { timeout, message: "Verify the exact persisted turn after the browser cancelled its SSE subscription" })
      .toMatch(/^(completed|failed|stopped)$/);
    expect(outcome, "The cancelled browser subscription must have a completed server-side turn").toBe("completed");
  }

  async sendAndWait(prompt: string, timeout = 300_000, options: CompletionOptions = {}): Promise<Locator> {
    const message = await this.startMessage(prompt);
    await this.waitForCompletion(timeout, options);
    await expect(message).not.toHaveText("");
    return message;
  }

  private completionIndicator(message = this.assistantMessages().last()): Locator {
    return message.locator('[data-slot="aui_assistant-message-completion-indicator"]')
      .getByText(/^(已完成|Completed?)$/);
  }

  async waitForDisplayedCompletion(message = this.assistantMessages().last()): Promise<void> {
    await expect(this.completionIndicator(message)).toBeVisible({ timeout: 90_000 });
  }

  async sendAndWaitForDisplayedCompletion(prompt: string): Promise<Locator> {
    const message = await this.startMessage(prompt);
    await this.waitForDisplayedCompletion(message);
    return message;
  }

  stopControl() {
    return this.page.getByRole("button", { name: /^(停止生成|Stop generating)$/i });
  }

  async stopGeneration(): Promise<void> {
    const stop = this.stopControl();
    await expect(stop).toBeVisible({ timeout: 120_000 });
    const stopped = this.page.waitForResponse(
      (response) => response.request().method() === "GET" && response.url().includes("/api/agent/stop/"),
      { timeout: 120_000 },
    );
    await stop.click();
    const response = await stopped;
    const body = await response.json().catch(() => ({}));
    if (!response.ok() || body?.status !== "success") {
      throw new Error("agent stop failed: HTTP " + response.status() + " body=" + JSON.stringify(body));
    }
    this.stoppedConversationId = this.currentConversationId();
    // A cancelled message is incomplete, so it has no Completed badge.
    await expect(this.stopControl()).toHaveCount(0, { timeout: 120_000 });
    await expect(this.page.locator("[data-workbench-composer], .aui-lexical-input")).toBeEditable();
    // Stop acknowledgement precedes persistence/worker finalization. Wait for
    // the owned stream's terminal history before continuing or reconnecting.
    await expect.poll(async () => {
      const { ok, status, payload } = await this.readConversation(this.currentConversationId());
      if (!ok) return `history_unavailable_${status}`;
      const history = payload.data?.[0];
      if (history?.streaming_message?.status === "streaming") return "streaming";
      const assistant = history?.message?.filter((item: any) => item.role === "assistant").at(-1);
      return assistant?.status || "missing";
    }, { timeout: 60000, intervals: [500, 1000, 2000] }).toMatch(/^(stopped|completed|failed)$/);
  }

  async persistedMessages(): Promise<Array<{ role: string; status: string; message: unknown }>> {
    const { status, payload } = await this.readConversation(this.currentConversationId());
    expect(status).toBe(200);
    expect(payload.code).toBe(0);
    const history = payload.data?.[0];
    expect(history).toBeTruthy();
    expect(history.streaming_message?.status).not.toBe("streaming");
    expect(Array.isArray(history.message)).toBe(true);
    return history.message.map((item: any) => ({ role: item.role, status: item.status, message: item.message }));
  }

  async captureConversationState(path: string, marker: string): Promise<void> {
    const { status, payload } = await this.readConversation(this.currentConversationId());
    const history = payload.data?.[0];
    const messages = (history?.message || []).map((item: any) => {
      const parts = Array.isArray(item.message) ? item.message : [];
      const final = parts.filter((part: any) => part.type === "final_answer").map((part: any) => String(part.content || "")).join("");
      const text = typeof item.message === "string" ? item.message : parts.map((part: any) => String(part.content || "")).join("");
      return {role:item.role, status:item.status, unit_types:parts.map((part:any)=>part.type),
        contains_expected_marker:text.includes(marker), final_contains_expected_marker:final.includes(marker),
        final_is_success:final.trim()==="success", final_length:final.length};
    });
    writeFileSync(path, JSON.stringify({conversation_id:this.currentConversationId(), http_status:status, code:payload.code,
      streaming_status:history?.streaming_message?.status || null, messages,
      ui_user_count:await this.userMessages().count(), ui_assistant_count:await this.assistantMessages().count()},null,2)+"\n");
  }

  async messageText(message: Locator): Promise<string> {
    return (await message.locator("[data-citation-index-map] .aui-md:visible").allTextContents()).join("\n").trim();
  }

  async assertTextStopsChanging(message: Locator): Promise<string> {
    let stopped = await this.messageText(message);
    let stableSamples = 0;
    await expect.poll(async () => {
      const current = await this.messageText(message);
      stableSamples = current === stopped ? stableSamples + 1 : 0;
      stopped = current;
      return stableSamples;
    }, {
      timeout: 10_000,
      intervals: [1000],
    }).toBeGreaterThanOrEqual(4);
    return stopped;
  }

  async renameActiveThread(title: string): Promise<void> {
    // Resolve the persisted row after a new local thread becomes server-owned.
    await this.openThread(await this.currentThreadTitle());
    const active = this.activeThread();
    await expect(active).toBeVisible();
    await active.hover();
    await active.locator("button").last().click();
    await this.page.getByRole("menuitem", { name: "重命名", exact: true }).click();
    const input = active.getByRole("textbox", { name: "重命名", exact: true });
    await expect(input).toBeVisible();
    await input.fill(title);
    const renamed = this.page.waitForResponse(
      (response) => response.request().method() === "POST" && response.url().includes("/api/conversation/rename"),
    );
    await input.press("Enter");
    const response = await renamed;
    const body = await response.json().catch(() => ({}));
    if (!response.ok() || body?.code !== 0) {
      throw new Error(`conversation rename failed: HTTP ${response.status()} body=${JSON.stringify(body)}`);
    }
    try {
      await expect(this.threadButton(title)).toBeVisible();
    } catch {
      const error = new Error("conversation rename API succeeded but the sidebar title did not update to " + title);
      error.name = "ProductFailure";
      throw error;
    }
  }

  async newConversation(displayName: string): Promise<void> {
    // A history item can also be named New Chat. Scope to the creation icon.
    const create = this.page.getByRole("button", { name: /新建?对话/, exact: true })
      .filter({ has: this.page.locator("svg.lucide-square-pen") });
    await expect(create).toHaveCount(1);
    await create.click();
    // New Chat resets this conversation while retaining the selected Agent.
    await expect(this.page.getByRole("heading", { name: displayName, exact: true })).toBeVisible();
    await expect(this.composerInput()).toBeEditable();
    await expect(this.userMessages()).toHaveCount(0);
    await expect(this.assistantMessages()).toHaveCount(0);
  }

  threadButton(title: string): Locator {
    // Status badges contribute to the button's accessible name. Match only
    // the exact title node inside history rows, not badges or creation actions.
    return this.page.locator('[class~="group/item"]').getByRole("button")
      // Generated titles may contain newlines; exact text matching normalizes
      // layout whitespace whereas the previous anchored raw regex did not.
      .filter({ has: this.page.getByText(title, { exact: true }) });
  }

  async openThread(title: string, occurrence?: "first" | "last"): Promise<void> {
    const matches = this.threadButton(title);
    const target = occurrence === "first" ? matches.first() : occurrence === "last" ? matches.last() : matches;
    await expect(target).toBeVisible();
    await this.dismissMissingEmbeddingWarning();
    await target.click();
    await expect(this.activeThread()).toContainText(title);
  }

  async deleteThread(title: string): Promise<void> {
    await this.openThread(title);
    const active = this.activeThread();
    await active.hover();
    await active.locator("button").last().click();
    await this.page.getByRole("menuitem", { name: "删除", exact: true }).click();
    const dialog = this.page.getByRole("dialog");
    await expect(dialog.getByText("确定要删除这个对话吗？此操作无法撤销。")).toBeVisible();
    await dialog.getByRole("button", { name: /确\s*定|删\s*除/ }).last().click();
    await expect(this.threadButton(title)).toHaveCount(0);
  }

  async deleteActiveThread(): Promise<void> {
    const active = this.activeThread();
    await expect(active).toBeVisible();
    await active.hover();
    await active.locator("button").last().click();
    await this.page.getByRole("menuitem", { name: "删除", exact: true }).click();
    const dialog = this.page.getByRole("dialog");
    await expect(dialog.getByText("确定要删除这个对话吗？此操作无法撤销。")).toBeVisible();
    await dialog.getByRole("button", { name: /确\s*定|删\s*除/ }).last().click();
    await expect(dialog).toHaveCount(0);
  }

  metadataButton(): Locator {
    // RuntimeMetadataEditor appends a key-count badge after saving. Match the
    // complete label (with optional badge) and the real editor's Braces icon;
    // sidebar conversation titles, including an exact "Metadata", are excluded.
    return this.page.getByRole("button", { name: /^Metadata(?:\s*\(\d+\))?$/ })
      .filter({ has: this.page.locator("svg.lucide-braces") });
  }

  async setRuntimeMetadata(value: Record<string, unknown>): Promise<void> {
    await this.metadataButton().click();
    const dialog = this.page.getByRole("dialog", { name: "Metadata" });
    const editor = dialog.locator("textarea");
    await editor.fill(JSON.stringify(value, null, 2));
    await dialog.getByRole("button", { name: "确定", exact: true }).click();
    await expect(dialog).toHaveCount(0);
  }

  async assertRuntimeMetadata(value: Record<string, unknown>): Promise<void> {
    await this.metadataButton().click();
    const dialog = this.page.getByRole("dialog", { name: "Metadata" });
    await expect(dialog.locator("textarea")).toHaveValue(JSON.stringify(value, null, 2));
    await dialog.getByRole("button", { name: "取消", exact: true }).click();
  }

  async selectKnowledge(name: string): Promise<void> {
    await this.page.getByRole("button", { name: "知识库", exact: true }).click();
    const dialog = this.page.getByRole("dialog", { name: "当前对话知识库" });
    // The current scope modal selects ResourceCards directly, not a mode radio.
    await dialog.getByRole("searchbox").fill(name);
    const item = dialog.getByRole("option", { name, exact: true });
    await expect(item).toBeVisible();
    if ((await item.getAttribute("aria-selected")) !== "true") await item.click();
    await expect(item).toHaveAttribute("aria-selected", "true");
    await dialog.getByRole("button", { name: "确认", exact: true }).click();
    await expect(dialog).toBeHidden();
  }

  async assertKnowledgeSelected(name: string, selected: boolean): Promise<void> {
    await this.page.getByRole("button", { name: "知识库", exact: true }).click();
    const dialog = this.page.getByRole("dialog", { name: "当前对话知识库" });
    await dialog.getByRole("searchbox").fill(name);
    await expect(dialog.getByRole("option", { name, exact: true }))
      .toHaveAttribute("aria-selected", String(selected));
    // Inspection must not save or change the conversation's scope.
    await dialog.getByRole("button", { name: "关闭", exact: true }).last().click();
    await expect(dialog).toBeHidden();
  }


  async uploadAttachment(payload: AttachmentPayload): Promise<void> {
    // The workbench composer exposes the file chooser directly through the
    // attachment button. Older layouts used 上传附件; the current label is
    // 添加附件. Both open the native file chooser.
    const attach = this.page
      .getByRole("button", { name: /上传附件|添加附件/ })
      .first();
    await expect(attach).toBeVisible();
    const chooser = this.page.waitForEvent("filechooser");
    await attach.click();
    await (await chooser).setFiles(payload);
    await expect(this.page.locator("[data-workbench-composer], .aui-lexical-input")).toBeVisible();
  }
}
