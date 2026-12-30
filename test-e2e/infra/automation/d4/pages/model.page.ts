// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, Locator, Page } from "playwright/test";
import type { Request } from "playwright/test";
import type { ModelAsset } from "../runner/runtime-config";
import { appPath } from "../runner/runtime-config";

const TYPE_LABEL: Record<string, string> = {
  llm: "大语言模型",
  embedding: "向量模型",
  stt: "语音识别模型",
  vlm: "图片理解模型",
  rerank: "重排模型",
};

export class ModelPage {
  constructor(readonly page: Page) {}
  private resolvedLlmDraft = false;
  private persistedDraftStatus: number | undefined;
  createdOutletId: number | undefined;

  private modelCard(capability: "llm" | "embedding"): Locator {
    const fieldKey = capability === "llm" ? "llm.main" : "embedding.embedding";
    // The product associates each model slot label with its select trigger.
    // Scope selection to that slot instead of the removed model-card layout.
    return this.page.locator(`[id="model-slot-${fieldKey}"]`).locator("xpath=..");
  }

  async open(): Promise<void> {
    await this.page.goto(appPath("/models"), { waitUntil: "domcontentloaded" });
    await expect(this.page.getByRole("heading", { name: "模型设置" })).toBeVisible();
  }

  private async selectByLabelText(modal: Locator, label: string, option: string): Promise<void> {
    // The deployed dialog does not expose a stable label association for the
    // Ant Design select. Model type is the first combobox in this dialog; role
    // lookup is stable across the current Tailwind/Ant markup variants.
    if (label !== "模型类型") throw new Error(`unsupported model select label: ${label}`);
    await modal.getByRole("combobox").first().click();
    await this.page.getByText(option, { exact: true }).last().click();
  }

  async openAddDialog(): Promise<Locator> {
    this.resolvedLlmDraft = false;
    this.persistedDraftStatus = undefined;
    this.createdOutletId = undefined;
    await this.page.getByRole("button", { name: "添加模型", exact: true }).click();
    const modal = this.page.getByRole("dialog", { name: "添加模型" });
    await expect(modal).toBeVisible();
    return modal;
  }

  async fillConfiguredModel(modal: Locator, asset: ModelAsset, displayName: string): Promise<void> {
    if (asset.capability === "llm") {
      this.resolvedLlmDraft = true;
      await modal.getByRole("textbox", { name: "服务地址", exact: true }).fill(asset.baseUrl);
      await modal.getByRole("textbox", { name: "实际请求模型名称", exact: true }).fill(asset.model);
      await modal.getByRole("textbox", { name: "显示名称", exact: true }).fill(displayName);
      await modal.getByLabel("API Key", { exact: true }).fill(asset.secret);
      const capacity = (label: string) => modal.locator(".ant-form-item")
        .filter({ has: this.page.getByText(label, { exact: true }) }).getByRole("spinbutton");
      await capacity("上下文窗口长度（Token）").fill("200000");
      await modal.getByRole("spinbutton", { name: "最大输出长度（Token）", exact: true }).fill("4096");
      await expect(modal.getByRole("button", { name: "添加模型", exact: true })).toBeEnabled();
      return;
    }
    const customTab = modal.getByRole("tab", { name: "自定义接入", exact: true });
    await expect(customTab).toBeVisible();
    await customTab.click();
    const panel = modal.locator('[role="tabpanel"]:visible').last();
    await panel.getByRole("combobox").first().click();
    await this.page.getByText(TYPE_LABEL[asset.capability], { exact: true }).last().click();
    const field = (label: RegExp): Locator => panel.getByText(label).first().locator("xpath=..").locator("input").first();
    await field(/^模型名称/).fill(asset.model);
    await field(/^Base URL/).fill(asset.baseUrl);
    await field(/^API Key/).fill(asset.secret);

    await panel.getByRole("button", { name: "高级设置", exact: true }).click();
    const advanced = this.page.getByRole("dialog", { name: /^高级设置/ }).last();
    await expect(advanced).toBeVisible();
    const displayLabel = advanced.getByText(/^(显示名称|Display Name)$/).first();
    await expect(displayLabel).toBeVisible();
    await displayLabel.locator("xpath=../..").locator("input").first().fill(displayName);
    if (asset.capability === "embedding" && asset.dimension) {
      const dimension = advanced.getByText(/^(向量维度|Dimension)$/).first().locator("xpath=../..").locator("input").first();
      if (await dimension.count()) await dimension.fill(String(asset.dimension));
    }
    await advanced.getByRole("button", { name: "确定", exact: true }).click();
  }

  async verifyDraft(modal: Locator): Promise<number> {
    if (this.resolvedLlmDraft) {
      const automaticProbes: string[] = [];
      const trackProbe = (request: Request) => {
        if (new URL(request.url()).pathname === "/api/model/outlet_validations")
          automaticProbes.push(request.url());
      };
      this.page.on("request", trackProbe);
      const createdPromise = this.page.waitForResponse((response) =>
        new URL(response.url()).pathname === "/api/model/outlets" && response.request().method() === "POST");
      await modal.getByRole("button", { name: "添加模型", exact: true }).click();
      const created = await createdPromise;
      if (!created.ok()) throw new Error(`resolved model create returned ${created.status()}`);
      const saved = (await created.json()).data;
      expect(Number.isInteger(saved.model_id) && saved.model_id > 0).toBe(true);
      this.createdOutletId = saved.model_id;
      this.persistedDraftStatus = created.status();
      expect(saved.profile.capabilities.context.combined_window).toBe(200000);
      const outputLimit = saved.profile.capabilities.context.output_limit;
      expect(outputLimit).toBe(4096);
      // Saving only persists configuration; the user explicitly checks the row.
      await expect(modal).toBeHidden();
      this.page.off("request", trackProbe);
      expect(automaticProbes).toEqual([]);
      const validationPromise = this.page.waitForResponse((response) =>
        new URL(response.url()).pathname === "/api/model/outlet_validations" && response.request().method() === "POST",
        { timeout: 300000 });
      await this.libraryRow(saved.profile.identity.display_name)
        .getByRole("button", { name: "检测连通性", exact: true }).click();
      const validation = await validationPromise;
      if (!validation.ok()) throw new Error(`resolved connectivity returned ${validation.status()}`);
      expect((await validation.json()).data.ok).toBe(true);
      return validation.status();
    }
    const connectivityPromise = this.page.waitForResponse((r) => r.url().includes("/api/model/temporary_healthcheck") && r.request().method() === "POST", { timeout: 300000 });
    await modal.getByRole("button", { name: "校验连通性", exact: true }).click();
    const connectivity = await connectivityPromise;
    if (!connectivity.ok()) throw new Error(`temporary model connectivity returned ${connectivity.status()}`);
    await expect(modal.getByText("可用", { exact: true })).toBeVisible({ timeout: 300000 });
    return connectivity.status();
  }

  async submitDraft(modal: Locator, displayName: string): Promise<number> {
    if (this.resolvedLlmDraft) {
      if (this.persistedDraftStatus === undefined) throw new Error("resolved draft has not been saved and checked");
      await expect(modal).toBeHidden();
      return this.persistedDraftStatus;
    }
    // The deployed Ant button exposes the accessible name as `添 加` because
    // of its two-character spacing style.
    const addButton = modal.getByRole("button", { name: "保存", exact: true });
    if (await addButton.count() === 0) {
      const names = (await modal.getByRole("button").allTextContents()).map((value) => value.trim()).filter(Boolean);
      throw new Error(`model submit button is missing; dialog buttons=${JSON.stringify(names)}`);
    }
    await expect(addButton).toBeEnabled({ timeout: 30000 });
    const createPromise = this.page.waitForResponse((r) => {
      const path = new URL(r.url()).pathname;
      // Creation route names have changed across Nexent deployments. Restrict
      // the network oracle to a non-connectivity model POST; persistence is
      // independently proven below by reloading and locating the new model.
      return path.includes("/api/model/") && !path.endsWith("/temporary_healthcheck") && r.request().method() === "POST";
    });
    await addButton.click();
    const created = await createPromise;
    if (!created.ok()) throw new Error(`model create returned ${created.status()}`);
    // The click handler continues with config persistence and list refresh after
    // the first create response. Do not reload until the complete UI operation
    // has finished and the dialog has closed.
    await expect(modal).toBeHidden({ timeout: 300000 });
    return created.status();
  }

  async addConfiguredModel(asset: ModelAsset, displayName: string): Promise<{ connectivityStatus: number; createStatus: number }> {
    const modal = await this.openAddDialog();
    await this.fillConfiguredModel(modal, asset, displayName);
    const connectivityStatus = await this.verifyDraft(modal);
    const createStatus = await this.submitDraft(modal, displayName);
    return { connectivityStatus, createStatus };
  }

  async expectModel(displayName: string, capability: "llm" | "embedding"): Promise<void> {
    let persisted = false;
    for (let attempt = 0; attempt < 20; attempt += 1) {
      const response = await this.page.request.get("/api/model/list");
      if (response.ok()) {
        const payload = await response.json();
        persisted = JSON.stringify(payload?.data || []).includes(displayName);
        if (persisted) break;
      }
      await this.page.waitForTimeout(1000);
    }
    if (!persisted) throw new Error(`created model ${displayName} was not persisted by /api/model/list`);
    await this.page.reload({ waitUntil: "domcontentloaded" });
    const card = this.modelCard(capability);
    const displayPattern = new RegExp(displayName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    const selected = card.getByText(displayPattern).last();
    if (await selected.isVisible().catch(() => false)) return;
    const combobox = card.getByRole("combobox").first();
    await combobox.click();
    await expect(this.page.getByText(displayPattern).last()).toBeVisible();
    await this.page.keyboard.press("Escape");
  }

  async currentConfiguredModel(capability: "llm" | "embedding"): Promise<string> {
    const response = await this.page.request.get("/api/config/load_config");
    if (!response.ok()) throw new Error(`config load returned ${response.status()}`);
    const payload = await response.json();
    return String(payload?.config?.models?.[capability]?.displayName || "").trim();
  }

  async configureModel(displayName: string, capability: "llm" | "embedding"): Promise<{ healthStatus: number; saveStatus: number }> {
    const card = this.modelCard(capability);
    const current = await this.currentConfiguredModel(capability);
    if (current === displayName) return { healthStatus: 200, saveStatus: 200 };

    await card.getByRole("combobox").first().click();
    const option = this.page.getByText(displayName, { exact: true }).last();
    await expect(option).toBeVisible();
    await option.click();

    const proceed = this.page.getByRole("button", { name: "立即修改", exact: true });
    if (await proceed.waitFor({ state: "visible", timeout: 3000 }).then(() => true).catch(() => false)) {
      await proceed.click();
    }

    let persisted = false;
    for (let attempt = 0; attempt < 30; attempt += 1) {
      if (await this.currentConfiguredModel(capability) === displayName) {
        persisted = true;
        break;
      }
      await this.page.waitForTimeout(1000);
    }
    if (!persisted) throw new Error(`configured model ${displayName} was not persisted`);

    const healthStatus = await this.verifyPersistedModel(displayName, capability);

    return { healthStatus, saveStatus: 200 };
  }

  async modelExists(displayName: string, capability: "llm" | "embedding"): Promise<boolean> {
    const response = await this.page.request.get("/api/model/list");
    if (!response.ok()) throw new Error(`model list returned ${response.status()}`);
    const payload = await response.json();
    const models = payload?.data || payload?.models || payload || [];
    return models.some((model: any) => {
      const name = model.displayName ?? model.display_name;
      const type = model.type ?? model.model_type;
      return name === displayName && type === capability;
    });
  }

  async alignPersistedModel(asset: ModelAsset, displayName: string, capability: "llm" | "embedding"): Promise<"reused" | "updated"> {
    const response = await this.page.request.get("/api/model/list");
    if (!response.ok()) throw new Error(`model list returned ${response.status()}`);
    const payload = await response.json();
    const models = payload?.data || payload?.models || payload || [];
    const model = models.find((candidate: any) => {
      const name = candidate.displayName ?? candidate.display_name;
      const type = candidate.type ?? candidate.model_type;
      return name === displayName && type === capability;
    });
    if (!model) throw new Error(`configured real model ${displayName} is missing`);

    const currentName = model.name ?? model.model_name;
    if (capability === "llm" && currentName !== asset.model) {
      throw new Error("configured LLM outlet identity differs from the fixed model asset; create a separate outlet");
    }
    const currentUrl = model.apiUrl ?? model.api_url ?? model.base_url;
    const currentFactory = model.source ?? model.model_factory;
    const expectedFactory = asset.provider === "openai-compatible" ? "OpenAI-API-Compatible" : asset.provider;
    const normalizeEmbeddingUrl = (value: string) => value.replace(/\/embeddings\/?$/, "").replace(/\/$/, "");
    const urlMatches = capability === "embedding"
      ? normalizeEmbeddingUrl(String(currentUrl || "")) === normalizeEmbeddingUrl(asset.baseUrl)
      : currentUrl === asset.baseUrl;
    // Official embedding providers may retain their product factory while the
    // test asset describes the common OpenAI-compatible protocol.
    const factoryMatches = capability === "embedding" || currentFactory === expectedFactory;
    if (currentName === asset.model && urlMatches && (capability === "llm" || factoryMatches)) return "reused";

    const body: Record<string, unknown> = {
      model_name: asset.model,
      base_url: asset.baseUrl,
      api_key: asset.secret,
      model_factory: expectedFactory,
    };
    if (capability === "llm") delete body.model_factory;
    if (capability === "embedding" && asset.dimension) body.max_tokens = asset.dimension;
    const updated = await this.page.request.post(`/api/model/update?display_name=${encodeURIComponent(displayName)}`, { data: body });
    if (!updated.ok()) throw new Error(`configured real model alignment returned ${updated.status()}`);
    return "updated";
  }

  async verifyPersistedModel(displayName: string, capability: "llm" | "embedding", dependencyCheck = false): Promise<number> {
    const attempts = dependencyCheck ? 3 : 1;
    const transientStatuses = [429, 502, 503, 504];
    let lastStatus = 0;
    let lastMessage = "";
    let dependencyFailure = false;
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      if (attempt > 0) await this.page.waitForTimeout(2000);
      let response: any;
      try {
        response = await this.page.request.post(`/api/model/healthcheck?display_name=${encodeURIComponent(displayName)}&model_type=${capability}`);
      } catch (error) {
        lastMessage = `persisted model healthcheck transport failed: ${String((error as Error)?.message || error)}`;
        dependencyFailure = dependencyCheck;
        continue;
      }
      lastStatus = response.status();
      if (!response.ok()) {
        lastMessage = `persisted model healthcheck returned ${response.status()}`;
        if (dependencyCheck && transientStatuses.includes(response.status())) {
          dependencyFailure = true;
          continue;
        }
        dependencyFailure = false;
        break;
      }
      const payload = await response.json().catch(() => null);
      const data = payload?.data;
      if (!data || typeof data !== "object" || typeof data.connectivity !== "boolean") {
        lastMessage = `persisted model healthcheck response contract is invalid for ${displayName}`;
        dependencyFailure = false;
        break;
      }
      if (data.connectivity === true) return response.status();
      const detail = data.error ?? data.message ?? "";
      lastMessage = `configured real model ${displayName} is unavailable${detail ? `: ${String(detail)}` : ""}`;
      dependencyFailure = dependencyCheck;
    }
    const error = new Error(lastMessage || `persisted model healthcheck returned ${lastStatus}`);
    // Only transient/provider failures are dependency blocks. Auth failures,
    // missing records and response-contract anomalies stay product failures.
    error.name = dependencyFailure ? "DependencyFailure" : "ProductFailure";
    throw error;
  }

  async checkAllConnectivity(displayName: string): Promise<void> {
    const responsePromise = this.page.waitForResponse((r) => r.url().includes("/api/model/healthcheck") && r.url().includes(encodeURIComponent(displayName)), { timeout: 300000 });
    await this.page.getByRole("button", { name: "检查模型连通性" }).click();
    const response = await responsePromise;
    if (!response.ok()) throw new Error(`persisted model healthcheck returned ${response.status()}`);
  }

  libraryRow(displayName: string): Locator {
    const library = this.page.getByRole("heading", { name: "模型库", exact: true }).locator("xpath=ancestor::section[1]");
    const name = this.page.getByTestId("model-display-name")
      .and(this.page.getByText(displayName, { exact: true }));
    return library.locator("[data-model-row]").filter({ has: name });
  }

  async searchLibraryRow(displayName: string): Promise<Locator> {
    // The library is paginated (eight rows per page). Search through the UI
    // before locating the row; the configured-slot combobox is not the library.
    const library = this.page.getByRole("heading", { name: "模型库", exact: true }).locator("xpath=ancestor::section[1]");
    await library.getByPlaceholder("搜索模型名 / 自定义名称 / API 地址", { exact: true }).fill(displayName);
    return this.libraryRow(displayName);
  }

  async openEditDialog(displayName: string, typeLabel: string): Promise<Locator> {
    const row = await this.searchLibraryRow(displayName);
    await expect(row).toBeVisible();
    const edit = row.getByRole("button", { name: /^编辑(?: · .+)?$/ });
    await expect(edit).toHaveCount(1);
    await edit.click();
    const editor = this.page.getByRole("dialog", { name: /^(编辑模型|编辑模型出口)$/ });
    await expect(editor).toBeVisible();
    return editor;
  }

  async saveEditWithoutReplacingCredential(
    displayName: string,
    capability: "llm" | "embedding",
  ): Promise<Record<string, unknown>> {
    const editor = await this.openEditDialog(displayName, capability === "llm" ? "大语言模型" : "嵌入模型");
    const secret = editor.locator("input[type='password']");
    await expect(secret).toHaveValue(capability === "llm" ? "********" : "");
    if (capability === "llm") await expect(editor.getByText(/星号表示已保存密钥/)).toBeVisible();
    else await expect(secret).toHaveAttribute("placeholder", /留空|保持|existing/i);
    const save = editor.getByRole("button", { name: /^保\s*存$/ });
    await expect(save).toBeEnabled();
    const saved = this.page.waitForResponse(
      (response) => capability === "llm"
        ? response.request().method() === "PATCH" && /\/api\/model\/outlets\/\d+$/.test(new URL(response.url()).pathname)
        : response.request().method() === "POST" && response.url().includes("/api/model/update"),
    );
    await save.click();
    const response = await saved;
    if (!response.ok()) throw new Error(`credential-preserving model edit returned ${response.status()}`);
    const request = response.request();
    const body = request.postDataJSON() as Record<string, unknown>;
    if ("api_key" in body || "apiKey" in body) {
      throw new Error("blank model edit unexpectedly sent an API key replacement");
    }
    await expect(editor).toBeHidden();
    await this.verifyPersistedModel(displayName, capability);
    return body;
  }

  async savedLlmConfiguration(displayName: string): Promise<Record<string, unknown>> {
    const listing = await this.page.request.get("/api/model/list");
    expect(listing.ok()).toBe(true);
    const model = (await listing.json()).data.find((item: any) =>
      (item.display_name ?? item.displayName) === displayName && (item.model_type ?? item.type) === "llm");
    expect(model).toBeTruthy();
    const response = await this.page.request.get(`/api/model/outlets/${model.model_id ?? model.id}`);
    expect(response.ok()).toBe(true);
    const saved = (await response.json()).data;
    expect(saved.has_credential).toBe(true);
    return { context: saved.profile.capabilities.context, parameters: saved.profile.parameter_values,
      model: saved.profile.identity.request_model_id, baseUrl: saved.profile.connection.base_url };
  }

  async deleteModel(displayName: string): Promise<void> {
    const response = await this.page.request.post(`/api/model/delete?display_name=${encodeURIComponent(displayName)}`);
    if (!response.ok() && response.status() !== 404) throw new Error(`model cleanup returned ${response.status()}`);
  }
}
