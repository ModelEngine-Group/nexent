// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { Locator } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";
import { prepareReasoningControls } from "./model-fixture";

journey("WB-CONTROLS-D4-003", async ({ page, contract, expect }) => {
  await page.setViewportSize({ width: 1441, height: 1244 });
  const fixture = await prepareReasoningControls(page);
  const { writes, preferenceWrites } = fixture;
  const capabilityIssues: string[] = [];
  await page.reload();
  type Run = {
    body: Record<string, any>;
    preferences: Record<string, unknown>;
  };
  const requests: Run[] = [];
  const captureRun = (body: Run["body"]): Run => ({
    body,
    preferences: fixture.capturePreferences(
      body as Parameters<typeof fixture.capturePreferences>[0],
    ),
  });
  const reply = (answer: string) =>
    [
      { type: "final_answer", content: answer, unit_index: 0 },
      { type: "done", content: "" },
    ]
      .map((event) => "data: " + JSON.stringify(event) + "\n\n")
      .join("");
  await page.route("**/api/agent/run", async (route) => {
    requests.push(captureRun(route.request().postDataJSON()));
    await route.fulfill({
      contentType: "text/event-stream",
      headers: fixture.runHeaders(
        route.request(),
        1200 + requests.length,
        "Reasoning controls " + requests.length,
      ),
      body: reply("Fixture answer " + requests.length),
    });
  });
  const options = [
    ["none", "无"],
    ["minimal", "极低"],
    ["low", "低"],
    ["medium", "中"],
    ["high", "高"],
    ["xhigh", "极高"],
    ["max", "最高"],
  ];
  const trigger = page.locator('[data-slot="model-selector-trigger"]');
  const settings = page.locator('[data-slot="model-selector-content"]');
  const effort = settings.locator(
    '[data-slot="model-selector-effort"] .ant-select',
  );
  const effortValue = effort.locator(".ant-select-content[title]");
  const popup = page.locator("[data-model-effort-popup]:visible");
  const popupOptions = popup.locator(".ant-select-item-option");
  const selectOption = (label: string) =>
    popupOptions.filter({ has: page.getByText(label, { exact: true }) });
  const serviceDefault = effort.getByText("默认", { exact: true });
  const historyRow = (name: string) => page.getByText(name, { exact: true });
  const openHistoryGroup = async (name: string) => {
    if (!(await historyRow(name).isVisible())) {
      await page
        .getByRole("button", { name: /^Internal Analyst/ })
        .first()
        .click();
    }
    await expect(historyRow(name)).toBeVisible();
  };
  const check = (valid: boolean, detail: string) => {
    if (!valid) capabilityIssues.push(detail);
  };
  const open = async () => {
    if (
      !(await page
        .locator('[data-slot="model-selector-content"][data-state="open"]')
        .isVisible())
    )
      await trigger.click();
    await expect(settings).toBeVisible();
    await expect(settings).toHaveAttribute("data-state", "open");
  };
  const setThinking = async (enabled: boolean) => {
    await open();
    const toggle = settings.getByRole("switch");
    if ((await toggle.getAttribute("aria-checked")) !== String(enabled))
      await toggle.click();
    await expect(toggle).toHaveAttribute("aria-checked", String(enabled));
  };
  const settledBounds = async (locator: Locator) => {
    // Measure in the same frame as the scale check. Select starts animating
    // after it becomes visible, which can move the top edge of an upward popup.
    let bounds: Awaited<ReturnType<Locator["boundingBox"]>>;
    await expect.poll(async () => {
      bounds = await locator.evaluate((element: HTMLElement) => {
        const { x, y, width, height } = element.getBoundingClientRect();
        if (
          !height ||
          Math.abs(height - element.offsetHeight) > 1 ||
          element.getAnimations().some((a) => a.playState === "running")
        ) return null;
        return { x, y, width, height };
      });
      return bounds;
    }).not.toBeNull();
    return bounds!;
  };
  const choose = async (label: string, verifyLayout = false) => {
    await open();
    await expect(effort.getByRole("combobox")).toBeEnabled();
    const panelBefore = verifyLayout
      ? await settledBounds(settings)
      : undefined;
    const effortBefore = verifyLayout ? await settledBounds(effort) : undefined;
    await effort.click();
    await expect(popup).toBeVisible();
    const dropdown = page
      .locator(".ant-select-dropdown:visible")
      .filter({ has: popup });
    const popupBefore = verifyLayout
      ? await settledBounds(dropdown)
      : undefined;
    await selectOption(label).click();
    await expect(effortValue).toHaveText(label);
    if (!panelBefore || !popupBefore || !effortBefore) return;
    await expect(effortValue).toHaveCSS("text-align", "right");
    const effortAfter = await settledBounds(effort);
    expect(effortAfter.width).toBeLessThanOrEqual(128);
    expect(
      Math.abs(
        effortAfter.x + effortAfter.width - effortBefore.x - effortBefore.width,
      ),
    ).toBeLessThanOrEqual(1);
    await effort.hover();
    const clear = effort.getByRole("button", { name: "清除" });
    await expect(clear).toBeVisible();
    await expect
      .poll(async () => {
        const right = await effortValue.evaluate((element) => {
          const range = document.createRange();
          range.selectNodeContents(element);
          const rect = range.getBoundingClientRect();
          return rect.width <= element.getBoundingClientRect().width + 1 &&
            element.scrollWidth <= element.clientWidth + 1
            ? rect.right
            : Infinity;
        });
        return (await clear.boundingBox())!.x - right;
      })
      .toBeGreaterThanOrEqual(2);
    await expect(effort.getByRole("combobox")).toBeEnabled();
    await effort.click();
    await expect(popup).toBeVisible();
    const selected = popupOptions.filter({
      has: page.getByText(label, { exact: true }),
    });
    await expect(selected).toHaveClass(/ant-select-item-option-selected/);
    const popupAfter = await settledBounds(dropdown);
    const separation = await selected.evaluate((element) => {
      const range = document.createRange();
      range.selectNodeContents(
        element.querySelector(".ant-select-item-option-content")!,
      );
      const icon = element.querySelector(".ant-select-item-option-state svg");
      return icon
        ? icon.getBoundingClientRect().left -
            range.getBoundingClientRect().right
        : null;
    });
    check(
      separation !== null && separation >= 4,
      label +
        ": expected checkmark with at least 4px text separation, got " +
        separation,
    );
    const panelAfter = await settledBounds(settings);
    for (const dimension of ["x", "y", "width"] as const) {
      check(
        Math.abs(panelAfter[dimension] - panelBefore[dimension]) <= 1,
        label + ": model panel shifted on " + dimension,
      );
      check(
        Math.abs(popupAfter[dimension] - popupBefore[dimension]) <= 1,
        label + ": effort popup shifted on " + dimension,
      );
    }
    await selected.click();
    // Let the nested Select finish closing before targeting the model menu.
    await expect(popup).toBeHidden();
  };
  const closeSettings = async () => {
    const advanced = page.getByRole("region", {
      name: "高级设置",
      exact: true,
    });
    if (await advanced.isVisible()) {
      await page.keyboard.press("Escape");
      await expect(advanced).toBeHidden();
    }
    if ((await trigger.getAttribute("aria-expanded")) === "true") {
      await trigger.click();
    }
    await expect(settings).toBeHidden();
  };
  const send = async (input: Locator, modelId = 1, query?: string) => {
    await closeSettings();
    const index = requests.length;
    const text = query ?? "Reasoning fixture " + index;
    await input.fill(text);
    const sendButton = page.getByRole("button", { name: "发送", exact: true });
    await sendButton.click();
    await expect.poll(() => requests.length).toBe(index + 1);
    await expect(
      page.getByText("Fixture answer " + (index + 1), { exact: true }),
    ).toBeVisible();
    await expect(sendButton).toBeVisible();
    const result = requests[index];
    expect(result.body.model_id).toBe(modelId);
    expect(result.body.query).toContain(text);
    expect(result.body.minio_files).toBeNull();
    expect(result.body.is_debug).toBe(false);
    expect(result.body).not.toHaveProperty("temperature");
    expect(result.body).not.toHaveProperty("top_p");
    expect(result.body).not.toHaveProperty("reasoning_effort");
    if (result.body.conversation_id)
      expect(result.body).not.toHaveProperty("model_parameter_preferences");
    if (modelId !== 1 && !query) {
      expect(result.preferences).not.toHaveProperty("temperature");
      expect(result.preferences).not.toHaveProperty("top_p");
    }
    return result;
  };
  const assertOptions = async () => {
    await open();
    const label = settings.getByText("思考强度", { exact: true });
    expect(
      await label.evaluate((element) => {
        const range = document.createRange();
        range.selectNodeContents(element);
        return range.getClientRects().length;
      }),
    ).toBe(1);
    await effort.click();
    await expect(popup).toBeVisible();
    const optionLabels = popupOptions.locator(".ant-select-item-option-content");
    await expect(optionLabels).toHaveText([
      "自动",
      ...options.map(([, label]) => label),
    ]);
    await selectOption("低").click();
    await expect(popup).toBeHidden();
    await choose("自动", true);
    await choose("低", true);
  };
  await contract.precondition(
    contract.expectedIds("preconditions")[0],
    async () => {
      await expect(trigger).toContainText("Fixture Model");
      await open();
      await expect(settings.getByRole("switch")).toHaveAttribute(
        "aria-checked",
        "false",
      );
      await expect(settings.getByRole("combobox")).toHaveCount(0);
    },
  );
  const checkModelMenu = async () => {
    const editor = page.getByRole("textbox", { name: "对话输入", exact: true });
    await closeSettings();
    for (const width of [1441, 679, 390]) {
      const height = width === 679 ? 480 : 800;
      await page.setViewportSize({ width, height });
      await editor.fill("Draft\nSecond line");
      await open();
      const menu = await settledBounds(settings);
      const button = await settledBounds(trigger);
      const gap = button.y - (menu.y + menu.height);
      expect(gap).toBeGreaterThanOrEqual(0);
      expect(gap).toBeLessThanOrEqual(10);
      expect(menu.x).toBeGreaterThanOrEqual(0);
      expect(menu.x + menu.width).toBeLessThanOrEqual(width + 1);
      expect(menu.y).toBeGreaterThanOrEqual(0);
      if (width === 1441) {
        expect(Math.abs(menu.x + menu.width - button.x - button.width)).toBeLessThanOrEqual(1);
        await editor.click({ position: { x: 8, y: 8 } });
      } else {
        await page.keyboard.press("Escape");
        await expect(settings).toBeHidden();
        await editor.click();
      }
      await expect(editor).toBeFocused();
      await expect(settings).toBeHidden();
      await expect(editor).toHaveValue("Draft\nSecond line");
      await editor.press("Control+End");
      await page.keyboard.type("!");
      await expect(editor).toHaveValue("Draft\nSecond line!");
      await expect(trigger).toContainText("Fixture Model");
      await editor.fill("");
    }
    await page.setViewportSize({ width: 1441, height: 1244 });
  };
  await contract.step(contract.expectedIds("steps")[0], async () => {
    await checkModelMenu();
    await setThinking(true);
    await expect(effortValue).toHaveText("中");
    await expect
      .poll(async () => {
        const effort = await settings
          .getByText("思考强度", { exact: true })
          .boundingBox();
        const advanced = await settings
          .getByRole("button", { name: "高级设置", exact: true })
          .getByText("高级设置", { exact: true })
          .boundingBox();
        return advanced!.y - effort!.y - effort!.height;
      })
      .toBeLessThanOrEqual(16);
    await assertOptions();
    await settings
      .getByRole("button", { name: "高级设置", exact: true })
      .hover();
    const temperature = page
      .getByRole("region", { name: "高级设置" })
      .getByRole("spinbutton", { name: "温度", exact: true });
    await temperature.fill("0.7");
    await temperature.press("Enter");
    for (const [value, label] of options) {
      await choose(label, true);
      const run = await send(page.locator("[data-workbench-composer]"));
      expect(run.body.workbench).toBeDefined();
      expect(run.preferences).toMatchObject({
        enable_thinking: true,
        reasoning_effort: value,
        temperature: 0.7,
      });
    }
  });
  await contract.step(contract.expectedIds("steps")[1], async () => {
    await page.goto(`${process.env.NEXENT_BASE_URL}/zh/newchat`);
    await page
      .getByRole("button", { name: /Internal Analyst/ })
      .first()
      .click();
    await checkModelMenu();
    await open();
    await expect(settings.getByRole("combobox")).toHaveCount(0);
    await setThinking(true);
    await expect(effortValue).toHaveText("高");
    await assertOptions();
    await settings
      .getByRole("button", { name: "高级设置", exact: true })
      .hover();
    const panel = page.getByRole("region", { name: "高级设置", exact: true });
    await panel
      .getByRole("spinbutton", { name: "温度", exact: true })
      .fill("0");
    await panel
      .getByRole("spinbutton", { name: "温度", exact: true })
      .press("Enter");
    await panel
      .getByRole("spinbutton", { name: "Top P", exact: true })
      .fill("0.8");
    await panel
      .getByRole("spinbutton", { name: "Top P", exact: true })
      .press("Enter");
    await page.keyboard.press("Escape");

    for (const [value, label] of options) {
      await choose(label, true);
      const run = await send(
        page.getByRole("textbox", { name: "对话输入", exact: true }),
      );
      expect(run.body).not.toHaveProperty("workbench");
      expect(run.preferences).toMatchObject({
        enable_thinking: true,
        reasoning_effort: value,
        temperature: 0,
        top_p: 0.8,
      });
    }
  });
  await contract.step(contract.expectedIds("steps")[2], async () => {
    await contract.assertion(
      contract.expectedIds("assertions")[0],
      async () => {
        for (const route of ["newchat", "workbench"] as const) {
          if (route === "workbench")
            await page.goto(`${process.env.NEXENT_BASE_URL}/zh/workbench`);
          await setThinking(true);
          await choose("自动");
          const input =
            route === "workbench"
              ? page.locator("[data-workbench-composer]")
              : page.getByRole("textbox", { name: "对话输入", exact: true });
          const auto = await send(input);
          expect(auto.preferences).toMatchObject({
            enable_thinking: true,
            reasoning_effort: "auto",
          });
          await setThinking(false);
          const off = await send(input);
          expect(off.preferences.enable_thinking).toBe(false);
          expect(off.body).not.toHaveProperty("reasoning_effort");
          await open();
          await expect(settings.getByRole("combobox")).toHaveCount(0);
          await setThinking(true);
          await expect(effortValue).toHaveText(
            route === "newchat" ? "高" : "中",
          );
          await choose("极高");
          await setThinking(false);
          await setThinking(true);
          await expect(effortValue).toHaveText(
            route === "newchat" ? "高" : "中",
          );
          await settings.getByText("Plain Model", { exact: true }).click();
          await open();
          await expect(settings.getByRole("combobox")).toHaveCount(0);
          await settings.getByText("Automatic Model", { exact: true }).click();
          await expect(trigger).toContainText("Automatic Model");
          await setThinking(true);
          await expect(serviceDefault).toBeVisible();
          await expect(trigger).toContainText("默认");
          await choose("高");
          await setThinking(false);
          await setThinking(true);
          await expect(serviceDefault).toBeVisible();
          await expect(trigger).toContainText("默认");
          const unconfigured = await send(input, 3);
          expect(unconfigured.preferences).toMatchObject({
            enable_thinking: true,
          });
          expect(unconfigured.preferences).not.toHaveProperty("reasoning_effort");
        }
        expect([...new Set(capabilityIssues)]).toEqual([]);
      },
    );
  });
  await contract.step(contract.expectedIds("steps")[3], async () => {
    await contract.assertion(
      contract.expectedIds("assertions")[1],
      async () => {
        fixture.useModels([1, 4, 5, 6, 7]);
        await page.goto(`${process.env.NEXENT_BASE_URL}/zh/workbench`);
        const beforeRequests = requests.length;
        const beforeWrites = writes.length;
        const reason = "当前模型不支持开启思考模式";
        for (const name of [
          "Missing Capability",
          "unknown Capability",
          "unsupported Capability",
        ]) {
          await open();
          await settings.getByText(name, { exact: true }).click();
          await page.mouse.move(0, 0);
          await open();
          const toggle = settings.getByRole("switch");
          await expect(toggle).toBeDisabled();
          await expect(toggle).toHaveAccessibleDescription(reason);
          await expect(
            settings.locator('[data-slot="model-selector-effort"] > p'),
          ).toHaveCount(0);
          await toggle.focus();
          await expect(page.getByRole("tooltip")).toHaveCount(0);
          await toggle.hover();
          await expect(page.getByRole("tooltip")).toHaveText(reason);
          await page.mouse.move(0, 0);
          await expect(page.getByRole("tooltip")).toHaveCount(0);
          await toggle.click({ force: true });
          await expect(page.getByRole("tooltip")).toHaveText(reason);
          await expect(toggle).toHaveAttribute("aria-checked", "false");
          await expect(settings.getByRole("combobox")).toHaveCount(0);
          await expect(trigger).toContainText(name);
          await trigger.click();
          await expect(settings).toBeHidden();
          await page.mouse.move(0, 0);
          await open();
          await expect(page.getByRole("tooltip")).toHaveCount(0);
          await settings.getByRole("switch").press("Enter");
          await expect(page.getByRole("tooltip")).toHaveText(reason);
          await expect(settings.getByRole("switch")).toHaveAttribute(
            "aria-checked",
            "false",
          );
          await trigger.click();
          await expect(settings).toBeHidden();
        }
        await open();
        await settings.getByText("Toggle Only Model", { exact: true }).click();
        await setThinking(true);
        await expect(settings.getByRole("switch")).toBeEnabled();
        await expect(
          settings.getByText("思考强度", { exact: true }),
        ).toHaveCount(0);
        await expect(settings.getByRole("combobox")).toHaveCount(0);
        await expect(settings.getByRole("slider")).toHaveCount(0);
        await trigger.click();
        const input = page.getByRole("textbox", {
          name: "对话输入",
          exact: true,
        });
        await input.fill("Unsent narrow-layout verification draft");
        for (const width of [679, 390]) {
          await page.setViewportSize({ width, height: 1244 });
          await expect
            .poll(
              async () =>
                (await trigger.getByTitle("Toggle Only Model").boundingBox())
                  ?.width ?? 0,
            )
            .toBeGreaterThan(16);
          const model = (await trigger.boundingBox())!;
          const sendButton = page.getByRole("button", {
            name: "发送",
            exact: true,
          });
          const sendBox = (await sendButton.boundingBox())!;
          const form = (await page
            .locator("form")
            .filter({ has: trigger })
            .boundingBox())!;
          expect(model.x).toBeGreaterThanOrEqual(form.x);
          expect(model.x + model.width).toBeLessThanOrEqual(sendBox.x);
          expect(sendBox.x + sendBox.width).toBeLessThanOrEqual(
            form.x + form.width + 1,
          );
          expect(sendBox.x + sendBox.width).toBeLessThanOrEqual(width);
          await trigger.click();
          await expect(settings).toBeVisible();
          await expect(settings.getByRole("switch")).toHaveAttribute(
            "aria-checked",
            "true",
          );
          await trigger.click();
          await expect(input).toHaveValue(
            "Unsent narrow-layout verification draft",
          );
        }
        await input.fill("");
        expect(requests).toHaveLength(beforeRequests);
        expect(writes).toHaveLength(beforeWrites);
      },
    );
  });
  await contract.step(contract.expectedIds("steps")[4], async () => {
    await contract.assertion(
      contract.expectedIds("assertions")[2],
      async () => {
        await page.setViewportSize({ width: 1441, height: 1244 });
        fixture.useModels([1, 2, 3]);
        const histories = [901, 902].map((id) => ({
          conversation_id: id,
          agent_id: 7,
          conversation_title: `Model history ${id}`,
          create_time: Date.now(),
          update_time: Date.now(),
          last_activity_time: Date.now(),
          pinned_at: null,
        }));
        await fixture.setHistories(histories);
        let releaseHistory!: () => void;
        const pending = new Promise<void>((resolve) => {
          releaseHistory = resolve;
        });
        let targetReads = 0;
        await page.route(/\/api\/conversation\/90[12](?:\?|$)/, async (route) => {
          const id = Number(new URL(route.request().url()).pathname.split("/").at(-1));
          if (id === 902) {
            targetReads += 1;
            await pending;
          }
          await route.fulfill({
            json: {
              code: 0,
              data: [
                {
                  ...histories.find((row) => row.conversation_id === id),
                  workbench_config: null,
                  chat_mode: "execution",
                  message: [
                    {
                      role: "user",
                      message: `Saved input ${id}`,
                      message_id: id,
                      create_time: Date.now(),
                    },
                  ],
                },
              ],
            },
          });
        });
        await page.goto(
          `${process.env.NEXENT_BASE_URL}/zh/newchat?conversation_id=901`,
        );
        await expect(trigger).toContainText("Fixture Model");
        await openHistoryGroup("Model history 902");
        const input = page.getByRole("textbox", {
          name: "对话输入",
          exact: true,
        });
        const explicitSend = (text: string, modelId = 1) =>
          send(input, modelId, text);
        const defaultRun = await explicitSend("Default history model");
        expect(defaultRun.body.model_id).toBe(1);
        await open();
        await settings.getByText("Automatic Model", { exact: true }).click();
        await setThinking(true);
        await choose("低");
        await settings
          .getByRole("button", { name: "高级设置", exact: true })
          .hover();
        const panel = page.getByRole("region", {
          name: "高级设置",
          exact: true,
        });
        for (const [name, value] of [
          ["温度", "0"],
          ["Top P", "0.37"],
        ]) {
          await panel
            .getByRole("spinbutton", { name, exact: true })
            .fill(value);
          await panel
            .getByRole("spinbutton", { name, exact: true })
            .press("Enter");
        }
        await closeSettings();
        const selectedRun = await explicitSend("Selected history model", 3);
        const frozenRequests = JSON.stringify([defaultRun, selectedRun]);
        expect(selectedRun.body.model_id).toBe(3);
        const expectedGeneration = {
          enable_thinking: true,
          reasoning_effort: "low",
          temperature: 0,
          top_p: 0.37,
        };
        expect(selectedRun.preferences).toEqual(expectedGeneration);
        const beforeRequests = requests.length;
        const beforeWrites = writes.length;
        const beforePreferenceWrites = preferenceWrites.length;
        await input.fill("Draft retained during history switch");
        const composerNode = await input.elementHandle();
        try {
          await historyRow("Model history 902").click();
          await expect.poll(() => targetReads).toBe(1);
          await expect(
            page.locator('[data-agent-chat-page] [aria-busy="true"]'),
          ).toBeVisible();
          await expect(
            page.getByRole("status").filter({ hasText: "正在加载对话" }),
          ).toBeVisible();
          expect(
            await composerNode!.evaluate(
              (element) =>
                element.isConnected && Boolean(element.closest("[inert]")),
            ),
          ).toBe(true);
          const loadingComposer = page.locator("[inert] form").filter({ has: trigger });
          const protectedSend = loadingComposer.locator('button[aria-label="发送"]');
          await protectedSend.dispatchEvent("click");
          await composerNode!.dispatchEvent("keydown", { key: "Enter", code: "Enter" });
          await loadingComposer.dispatchEvent("submit", { bubbles: true, cancelable: true });
          expect(requests).toHaveLength(beforeRequests);
          expect(writes).toHaveLength(beforeWrites);
          expect(preferenceWrites).toHaveLength(beforePreferenceWrites);
        } finally {
          releaseHistory();
        }
        await expect(page.getByText("Saved input 902", { exact: true })).toBeVisible();
        await expect(page.getByText("Saved input 901", { exact: true })).toHaveCount(0);
        await expect(trigger).toContainText("Fixture Model");
        await open();
        await settings
          .getByRole("button", { name: "高级设置", exact: true })
          .hover();
        await expect(
          panel.getByRole("spinbutton", { name: "温度", exact: true }),
        ).toHaveValue("");
        await closeSettings();
        const afterSwitchRun = await explicitSend("Completed history switch");
        expect(afterSwitchRun.body.conversation_id).toBe(902);
        expect(requests).toHaveLength(beforeRequests + 1);
        await historyRow("Model history 901").click();
        await expect(trigger).toContainText("Automatic Model");
        await open();
        await expect(settings.getByRole("switch")).toHaveAttribute(
          "aria-checked",
          "true",
        );
        await expect(effortValue).toHaveText("低");
        await settings
          .getByRole("button", { name: "高级设置", exact: true })
          .hover();
        await expect(
          panel.getByRole("spinbutton", { name: "温度", exact: true }),
        ).toHaveValue("0");
        await expect(
          panel.getByRole("spinbutton", { name: "Top P", exact: true }),
        ).toHaveValue("0.37");
        await closeSettings();
        expect(requests).toHaveLength(beforeRequests + 1);
        expect(writes).toHaveLength(beforeWrites);
        expect(preferenceWrites).toHaveLength(beforePreferenceWrites);
        expect(JSON.stringify([defaultRun, selectedRun])).toBe(frozenRequests);
        const restoredRun = await explicitSend("Restored history model", 3);
        expect(restoredRun.body.model_id).toBe(3);
        expect(restoredRun.preferences).toEqual(expectedGeneration);
        expect(restoredRun.body).not.toHaveProperty("temperature");
        expect(restoredRun.body).not.toHaveProperty("top_p");
        expect(JSON.stringify([defaultRun, selectedRun])).toBe(frozenRequests);
      },
    );
  });
  await contract.step(contract.expectedIds("steps")[5], async () => {
    await contract.assertion(
      contract.expectedIds("assertions")[3],
      async () => {
        const createdTitle = "Created model binding";
        const histories = [
          {
            conversation_id: 1001,
            agent_id: 7,
            conversation_title: "Binding other history",
            create_time: Date.now(),
            update_time: Date.now(),
            last_activity_time: Date.now(),
            pinned_at: null,
          },
        ];
        const boundRuns: Run[] = [];
        await fixture.setHistories(histories);
        await page.route(/\/api\/conversation\/100[01](?:\?|$)/, (route) => {
          const id = Number(new URL(route.request().url()).pathname.split("/").at(-1));
          const message =
            id === 1000
              ? boundRuns.flatMap((run, index) => [
                  {
                    role: "user",
                    message: run.body.query,
                    message_id: 10000 + index * 2,
                  },
                  {
                    role: "assistant",
                    message: [
                      {
                        type: "final_answer",
                        content: `Binding answer ${index + 1}`,
                        unit_index: 0,
                      },
                    ],
                    message_id: 10001 + index * 2,
                  },
                ])
              : [
                  {
                    role: "user",
                    message: "Other saved input",
                    message_id: 11000,
                  },
                ];
          return route.fulfill({
            json: {
              code: 0,
              data: [
                {
                  ...histories.find((row) => row.conversation_id === id),
                  message,
                  workbench_config: null,
                  chat_mode: "execution",
                },
              ],
            },
          });
        });
        await page.route("**/api/agent/run", async (route) => {
          const body = route.request().postDataJSON();
          const captured = captureRun(body);
          requests.push(captured);
          boundRuns.push(captured);
          if (boundRuns.length === 1) {
            expect(body).not.toHaveProperty("conversation_id");
            histories.unshift({
              conversation_id: 1000,
              agent_id: 7,
              conversation_title: createdTitle,
              create_time: Date.now(),
              update_time: Date.now(),
              last_activity_time: Date.now(),
              pinned_at: null,
            });
          } else {
            expect(body.conversation_id).toBe(1000);
          }
          await route.fulfill({
            contentType: "text/event-stream",
            headers: fixture.runHeaders(route.request(), 1000, createdTitle),
            body: reply("Binding answer " + boundRuns.length),
          });
        });
        await page.goto(
          `${process.env.NEXENT_BASE_URL}/zh/newchat?conversation_id=1001`,
        );
        await expect(trigger).toContainText("Fixture Model");
        await page.getByRole("button", { name: "新对话", exact: true }).click();
        const input = page.getByRole("textbox", {
          name: "对话输入",
          exact: true,
        });
        await expect(input).toBeVisible();
        const sendBound = async (query: string) => {
          await closeSettings();
          const count = boundRuns.length;
          const response = page.waitForResponse(
            (r) =>
              r.url().endsWith("/api/agent/run") &&
              r.request().method() === "POST",
          );
          await input.fill(query);
          await page.getByRole("button", { name: "发送", exact: true }).click();
          expect((await response).headers().conversation_id).toBe("1000");
          await expect(
            page.getByText(`Binding answer ${count + 1}`, { exact: true }),
          ).toBeVisible();
          await expect(
            page.getByRole("button", { name: "发送", exact: true }),
          ).toBeVisible();
          return boundRuns[count];
        };
        const first = await sendBound(
          "First default run in a blank conversation",
        );
        expect(first.body.model_id).toBe(1);
        await openHistoryGroup("Binding other history");
        const createdRow = historyRow(createdTitle);
        const otherRow = historyRow("Binding other history");
        await expect(createdRow).toBeVisible({ timeout: 15000 });
        await open();
        await settings.getByText("Automatic Model", { exact: true }).click();
        await setThinking(true);
        await choose("低");
        await settings
          .getByRole("button", { name: "高级设置", exact: true })
          .hover();
        const panel = page.getByRole("region", {
          name: "高级设置",
          exact: true,
        });
        for (const [name, value] of [
          ["温度", "0"],
          ["Top P", "0.37"],
        ]) {
          await panel
            .getByRole("spinbutton", { name, exact: true })
            .fill(value);
          await panel
            .getByRole("spinbutton", { name, exact: true })
            .press("Enter");
        }
        await closeSettings();
        const selected = await sendBound(
          "Non-default run after server identity binding",
        );
        const expectedGeneration = {
          enable_thinking: true,
          reasoning_effort: "low",
          temperature: 0,
          top_p: 0.37,
        };
        expect(selected.body.model_id).toBe(3);
        expect(selected.preferences).toEqual(expectedGeneration);
        const frozen = JSON.stringify([first, selected]);
        const beforeWrites = writes.length;
        const beforePreferenceWrites = preferenceWrites.length;
        await otherRow.click();
        await expect(trigger).toContainText("Fixture Model");
        await createdRow.click();
        await expect(trigger).toContainText("Automatic Model");
        await open();
        await expect(settings.getByRole("switch")).toHaveAttribute(
          "aria-checked",
          "true",
        );
        await expect(effortValue).toHaveText("低");
        await settings
          .getByRole("button", { name: "高级设置", exact: true })
          .hover();
        await expect(
          panel.getByRole("spinbutton", { name: "温度", exact: true }),
        ).toHaveValue("0");
        await expect(
          panel.getByRole("spinbutton", { name: "Top P", exact: true }),
        ).toHaveValue("0.37");
        await closeSettings();
        await page.getByRole("button", { name: "新对话", exact: true }).click();
        await expect(trigger).toContainText("Fixture Model");
        await createdRow.click();
        await expect(trigger).toContainText("Automatic Model");
        expect(boundRuns).toHaveLength(2);
        expect(writes).toHaveLength(beforeWrites);
        expect(preferenceWrites).toHaveLength(beforePreferenceWrites);
        const restored = await sendBound("Restored new conversation run");
        expect(restored.body.model_id).toBe(3);
        expect(restored.preferences).toEqual(expectedGeneration);
        expect(restored.body).not.toHaveProperty("temperature");
        expect(restored.body).not.toHaveProperty("top_p");
        expect(boundRuns).toHaveLength(3);
        expect(JSON.stringify([first, selected])).toBe(frozen);
      },
    );
  });
});
