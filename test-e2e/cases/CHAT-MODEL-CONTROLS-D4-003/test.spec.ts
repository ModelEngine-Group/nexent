// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";
import { creatorEntries, prepareControls, enter, chooseModel, send, openControls, settings, input } from "../../infra/automation/d4/fixtures/model-controls";

journey("CHAT-MODEL-CONTROLS-D4-003", async ({ page, contract }) => {
  await page.setViewportSize({ width: 1441, height: 1244 });
  const state = await prepareControls(page);
  const panel = page.getByRole("region", { name: "高级设置", exact: true });
  const temperature = panel.getByRole("spinbutton", { name: "温度", exact: true });
  const topP = panel.getByRole("spinbutton", { name: "Top P", exact: true });
  const open = async () => {
    await openControls(page);
    const advanced = settings(page).getByRole("button", { name: "高级设置", exact: true });
    await advanced.focus(); await advanced.hover(); await expect(panel).toBeVisible();
  };
  const refreshed = () => page.waitForResponse(response => response.request().method() === "GET" &&
    /\/model\/outlets\/\d+$|\/model_preferences\/\d+$/.test(new URL(response.url()).pathname) && response.status() === 200);
  const set = async (t: string, p: string) => {
    await open();
    const temperatureSaved = refreshed();
    await temperature.fill(t); await temperature.press("Enter"); await temperatureSaved; await expect(temperature).toBeEnabled();
    const topPSaved = refreshed();
    await topP.fill(p); await topP.press("Enter"); await topPSaved; await expect(topP).toBeEnabled();
  };
  for (const id of contract.expectedIds("preconditions")) await contract.precondition(id, async () => {
    await enter(page, "workbench-agent"); await chooseModel(page, "Default A"); await open();
    await expect(temperature).toHaveValue("0.6"); await expect(topP).toHaveValue("0.85");
  });
  await contract.step(contract.expectedIds("steps")[0], async () => {
    for (const entry of creatorEntries) {
      await enter(page, entry); await chooseModel(page, "Default A"); await open();
      await expect(temperature).toHaveValue("0.6"); await expect(topP).toHaveValue("0.85");
      await expect(panel.getByRole("slider")).toHaveCount(0);
      await temperature.focus(); await topP.focus();
      expect(state.writes.filter(path => /workbench-config/.test(path))).toEqual([]);
      for (const [level, pValue] of [["0", "0.005"], ["0.7", "0.6"], ["2", "1"]]) {
        await set(level, pValue);
        await expect(temperature).toHaveValue(level);
        await expect(topP).toHaveValue(pValue);
      }
      const stepped = refreshed();
      await temperature.press("ArrowDown"); await stepped;
      await expect(temperature).toBeEnabled(); await expect(temperature).toHaveValue("1.9");
      for (const invalid of ["-0.1", "2.1"]) {
        await temperature.fill(invalid); await temperature.press("Enter");
        await expect(temperature).toHaveAttribute("aria-invalid", "true");
        await expect(panel.getByRole("alert")).toBeVisible();
      }
      const clear = panel.getByRole("button", { name: "清除", exact: true });
      await clear.first().click();
      await expect(topP).toHaveValue("1");
      await clear.last().click();
      await expect(temperature).toHaveValue("0.6"); await expect(topP).toHaveValue("0.85");
      await page.keyboard.press("Escape");
      const inherited = await send(page,state);
      expect(inherited.explicit.temperature ?? null).toBeNull();
      expect(inherited.explicit.top_p ?? null).toBeNull();
    }
  });
  await contract.step(contract.expectedIds("steps")[1], async () => {
    for (const entry of creatorEntries) {
      await enter(page, entry); await chooseModel(page, "Default A"); await set("0.7", "1"); await page.keyboard.press("Escape");
      await chooseModel(page, "Effort B"); await open(); await expect(temperature).toHaveValue("1"); await expect(topP).toHaveValue("1");
      await page.keyboard.press("Escape");
      await chooseModel(page, "Default A"); await open(); await expect(temperature).toHaveValue("0.7"); await expect(topP).toHaveValue("1"); await page.keyboard.press("Escape");
      const firstTurn = await send(page, state);
      expect(firstTurn.explicit).toMatchObject({ temperature: 0.7, top_p: 1 });
      await expect(input(page)).toBeEditable();
      if (entry.startsWith("workbench")) {
        await open(); await expect(temperature).toHaveValue("0.7"); await expect(topP).toHaveValue("1"); await page.keyboard.press("Escape");
        await page.getByRole("button", { name: entry === "workbench-agent" ? "智能体创建" : "技能创建", exact: true }).click();
        await page.getByRole("button", { name: entry === "workbench-agent" ? "技能创建" : "智能体创建", exact: true }).click();
        await open(); await expect(temperature).toHaveValue("0.6"); await page.keyboard.press("Escape");
      } else {
        await enter(page, entry); await open(); await expect(temperature).toHaveValue("0.6"); await expect(topP).toHaveValue("0.85"); await page.keyboard.press("Escape");
      }
    }
  });
  await contract.step(contract.expectedIds("steps")[2], async () => {
    for (const entry of creatorEntries) {
      await enter(page, entry); await chooseModel(page, "Effort B"); await set("0.7", "0.6"); await page.keyboard.press("Escape");
      const { body, effective } = await send(page, state);
      expect(body.model_id).toBe(3);
      expect(effective).toMatchObject({temperature:0.7,top_p:0.6});
      expect(body).not.toHaveProperty("generation_config");
      expect(body).not.toHaveProperty("temperature"); expect(body).not.toHaveProperty("top_p");
      if (body.workbench_config) {
        expect(body.workbench_config).not.toHaveProperty("generation_config");
      }
    }
  });
  for (const id of contract.expectedIds("assertions")) await contract.assertion(id, async () => {
    expect(state.requests).toHaveLength(12);
    expect(state.writes.filter(path => /\/model\/|\/config\/save/.test(path))).toEqual([]);
    expect(state.requests.every(({ body }) => !JSON.stringify(body).includes("temperatureLevel"))).toBe(true);
  });
});
