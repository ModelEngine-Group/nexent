// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, type BrowserContext, type Page } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import { appPath } from "../../infra/automation/d4/runner/runtime-config";
import { loginCurrent, loginIsolated } from "../../infra/automation/d4/runner/sessions";
import { resolveReadyAsset } from "../../infra/automation/d4/runner/assets";
import { ChatPage } from "../../infra/automation/d4/pages/chat.page";

async function accessibleRoutes(page: import("playwright/test").Page): Promise<string[]> {
  const response = await page.request.get("/api/user/current_user_info");
  if (!response.ok()) throw new Error(`current user lookup returned ${response.status()}`);
  const body = await response.json();
  const permissionNodes = (body?.data?.user?.accessibleRoutes || []).map(String);
  // SideNavigation contains permission-only parent nodes with no page and a
  // legacy `/chat` key whose actual navigationPath is `/newchat`.
  const parentNodes = new Set(["/agent-dev", "/resource-space", "/space"]);
  return [...new Set(permissionNodes
    .filter((route: string) => !parentNodes.has(route))
    .map((route: string) => route === "/chat" ? "/newchat" : route))];
}

function productRoute(pathname: string): string {
  const withoutLocale = pathname.replace(/^\/(?:zh|en)(?=\/|$)/, "");
  return withoutLocale || "/";
}

const INTERACTIVE_TAGS = ["A", "BUTTON", "INPUT", "SELECT", "TEXTAREA"];
const FOCUS_TIMEOUT_MS = 2000;

type FocusState = {
  focused: boolean;
  tag: string;
  role: string | null;
  tabIndex: number;
  label: string;
  insideDialog: boolean;
  html: string;
};

async function focusState(page: Page): Promise<FocusState> {
  return page.evaluate(() => {
    const active = document.activeElement;
    const isBody = !active || active === document.body || active === document.documentElement;
    const target = (isBody ? document.body : active) as HTMLElement;
    const label = (target.getAttribute("aria-label") || target.innerText || target.textContent || "")
      .replace(/\s+/g, " ").trim().slice(0, 100);
    return {
      focused: !isBody,
      tag: target.tagName,
      role: target.getAttribute("role"),
      tabIndex: target.tabIndex,
      label,
      insideDialog: !isBody && Boolean(active!.closest("[role='dialog']")),
      html: target.outerHTML.slice(0, 240),
    };
  });
}

// A focused control should be present immediately after Tab. Use a short,
// explicit wait instead of the 30 second locator default so a missed focus is
// reported with the actual activeElement diagnostics.
async function expectFocused(page: Page, description: string, requireInteractive = true): Promise<FocusState> {
  await expect.poll(async () => {
    const focus = await focusState(page);
    return focus.focused ? "FOCUSED" : `BODY: ${focus.html}`;
  }, {
    timeout: FOCUS_TIMEOUT_MS,
    message: `${description}: Tab did not move focus to an interactive control`,
  }).toBe("FOCUSED");
  const focus = await focusState(page);
  if (requireInteractive) {
    // The tab sequence legitimately includes AntD's focusable DIV tab stops
    // (for example template options). Any non-negative tabIndex is interactive.
    expect(
      INTERACTIVE_TAGS.includes(focus.tag) || focus.tabIndex >= 0,
      `${description}: focused ${focus.tag} role=${focus.role} tabindex=${focus.tabIndex} ${focus.label || focus.html}`,
    ).toBe(true);
  }
  return focus;
}

async function waitForAppReady(page: Page): Promise<void> {
  const nav = page.getByRole("navigation");
  await expect(nav).toBeVisible();
  await expect(nav.getByRole("button").first()).toBeVisible();
  await expect(nav.getByRole("button").first()).toBeEnabled();
  await expect(page.getByRole("main")).toBeVisible();
  await expect(page.locator(".route-loading-skeleton")).toHaveCount(0);
  await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
}

journey("PW-UI-02", async (context) => {
  const { page, expect } = context;
  let trigger!: import("playwright/test").Locator;
  let dialogFocused = false;
  let focusReturned = false;
  let sent = false;
  let agentTriggerNamed = false;
  let modelTriggerNamed = false;
  await executeFixedScenario(context, {
    preconditions: [
      async () => { await loginCurrent(page, "tenant_a_admin"); return "stable tenant administrator login is ready"; },
      async () => "all navigation and activation in this case uses Playwright keyboard APIs",
    ],
    steps: [
      async () => {
        await page.goto(appPath("/agents"), { waitUntil: "domcontentloaded" });
        await waitForAppReady(page);
        await expect(page.getByRole("main").getByRole("button", { name: /^(创建智能体|新建智能体)$/ })).toBeVisible();
        // Start the keyboard sequence from the document body, not from an
        // element that received focus while the SPA was still mounting.
        await page.evaluate(() => {
          if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
        });
        await expect.poll(async () => (await focusState(page)).focused, {
          timeout: FOCUS_TIMEOUT_MS,
          message: "focus should be released to the document body before tabbing",
        }).toBe(false);
        let previous = await focusState(page);
        const visited = new Set<string>();
        for (let i = 0; i < 8; i += 1) {
          await page.keyboard.press("Tab");
          const current = await expectFocused(page, `Tab ${i + 1} from the top of /agents`);
          expect(current.html, `Tab ${i + 1} should advance focus from ${previous.tag} ${previous.label}`).not.toBe(previous.html);
          visited.add(current.html);
          previous = current;
        }
        expect(visited.size).toBeGreaterThan(1);
        return "sequential Tab navigation reached multiple interactive navigation/content controls";
      },
      async () => {
        trigger = page.getByRole("button", { name: /^(创建智能体|新建智能体)$/ });
        await expect(trigger).toBeVisible();
        agentTriggerNamed = Boolean(((await trigger.getAttribute("aria-label")) || (await trigger.innerText())).trim());
        await trigger.focus();
        await page.keyboard.press("Enter");
        await expect(page.getByRole("dialog", { name: "创建智能体" })).toBeVisible();
        return "opened the safe Create Agent dialog from Agents using keyboard activation only";
      },
      async () => {
        const dialog = page.getByRole("dialog", { name: "创建智能体" });
        await expect(dialog).toBeVisible();
        for (let i = 0; i < 6; i += 1) {
          await page.keyboard.press("Tab");
          // AntD may focus the dialog container itself while cycling its trap;
          // the contract here is that focus never escapes to the background.
          const focus = await expectFocused(page, `Create Agent dialog Tab ${i + 1}`, false);
          expect(focus.insideDialog, `Dialog Tab ${i + 1} escaped to ${focus.html}`).toBeTruthy();
        }
        dialogFocused = true;
        return "dialog focus cycled among its form/buttons without escaping to the background";
      },
      async () => {
        await page.keyboard.press("Escape");
        await expect(page.getByRole("dialog", { name: "创建智能体" })).toBeHidden();
        await expect.poll(() => trigger.evaluate((node) => node === document.activeElement), {
          timeout: FOCUS_TIMEOUT_MS,
          message: "Escape should restore focus to the dialog trigger",
        }).toBe(true);
        focusReturned = await trigger.evaluate((node) => node === document.activeElement);
        expect(focusReturned).toBeTruthy();
        return "Escape closed the dialog and restored focus to the New Agent trigger";
      },
      async () => {
        await page.goto(appPath("/models"), { waitUntil: "domcontentloaded" });
        await waitForAppReady(page);
        const add = page.getByRole("button", { name: "添加模型", exact: true });
        await expect(add).toBeVisible();
        await expect(add).toBeEnabled();
        modelTriggerNamed = Boolean(((await add.getAttribute("aria-label")) || (await add.innerText())).trim());
        await add.focus();
        await page.keyboard.press("Enter");
        const addDialog = page.getByRole("dialog", { name: "添加模型" });
        await expect(addDialog).toBeVisible();
        // Radix dialogs deliberately ignore Escape (DialogContent prevents it),
        // so close through the dialog's own Close button with the keyboard.
        const close = addDialog.locator('[data-slot="dialog-close"]');
        await expect(close).toBeVisible();
        await close.focus();
        await page.keyboard.press("Enter");
        await expect(addDialog).toBeHidden();
        return "repeated keyboard dialog open/close on the real Models form";
      },
      async () => {
        const agent = resolveReadyAsset("agents", "d4_chat_display_name", "PW-UI-02");
        const chat = new ChatPage(page);
        await chat.openAgent(agent);
        const composer = page.locator("[data-workbench-composer], .aui-lexical-input").first();
        await expect(composer).toBeVisible();
        await composer.focus();
        await page.keyboard.type("只回复 OK");
        const send = page.getByRole("button", { name: "发送" });
        await expect(send).toBeEnabled();
        // The model selector and attachment controls are valid tab stops between
        // the composer and Send. Follow the real tab order instead of assuming
        // that Send is the immediately adjacent control.
        let sendFocused = false;
        for (let i = 0; i < 8; i += 1) {
          await page.keyboard.press("Tab");
          sendFocused = await send.evaluate((node) => node === document.activeElement);
          if (sendFocused) break;
        }
        expect(sendFocused).toBeTruthy();
        await page.keyboard.press("Enter");
        sent = true;
        return "focused Composer, entered text, tabbed to Send and triggered it by keyboard";
      },
      async () => {
        expect(agentTriggerNamed && modelTriggerNamed).toBeTruthy();
        return "representative critical controls expose readable accessible names";
      },
    ],
    assertions: [
      async () => "primary navigation, Agent dialog and Models dialog were keyboard reachable",
      async () => { expect(dialogFocused && focusReturned).toBeTruthy(); return "dialog focus stayed trapped and returned to its trigger after Escape"; },
      async () => { expect(sent).toBeTruthy(); return "chat Send was keyboard-triggered on a published runnable Agent"; },
    ],
  });
});
