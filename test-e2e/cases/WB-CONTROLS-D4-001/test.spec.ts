// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";
import { prepareWorkbench } from "../../infra/automation/d4/fixtures/workbench-controls";

journey("WB-CONTROLS-D4-001", async ({ page, contract }) => {
  const pageSize = 10;
  const resourceCount = pageSize + 1;
  const state = await prepareWorkbench(page, resourceCount, {longDescriptions: true, histories: ["Header Search Alpha", "Header Search Beta"].map((conversation_title,i)=>({conversation_id: 91+i, conversation_title, create_time: Date.now(), update_time: Date.now()}))});
  await contract.precondition(contract.expectedIds("preconditions")[0], async () => {
    await expect(page.locator("[data-workbench-composer]")).toBeVisible();
  });
  await contract.step(contract.expectedIds("steps")[0], async () => {
    const sendPage = await page.context().newPage();
    try {
      await contract.assertion(contract.expectedIds("assertions")[0], async () => {
        await prepareWorkbench(sendPage);
        const input = sendPage.locator("[data-workbench-composer]");
        const send = sendPage.getByRole("button", { name: "发送", exact: true });
        const stop = sendPage.getByRole("button", { name: "停止生成", exact: true });
        const question = "Workbench send-state check";
        const answer = "Workbench fixture answered";
        let releaseResponse!: () => void;
        const pendingResponse = new Promise<void>(resolve => { releaseResponse = resolve; });
        let calls = 0;
        await sendPage.route("**/api/agent/run", async route => {
          calls += 1;
          await pendingResponse;
          await route.fulfill({
            status: 200,
            headers: { conversation_id: "101" },
            contentType: "text/event-stream",
            body: [{ type: "final_answer", content: answer }, { type: "done", content: "" }]
              .map(event => `data: ${JSON.stringify(event)}\n\n`).join(""),
          });
        });
        try {
          await expect(send).toBeDisabled();
          await expect(send.locator(".lucide-send")).toBeVisible();
          await expect(stop).toBeHidden();
          await input.fill(question);
          await expect(send).toBeEnabled();
          const [request] = await Promise.all([
            sendPage.waitForRequest(request => request.method() === "POST" && new URL(request.url()).pathname === "/api/agent/run"),
            send.click(),
          ]);
          expect(request.postDataJSON().query).toBe(question);
          await expect(stop).toBeEnabled();
          await expect(stop.locator("svg")).toBeVisible();
          await expect(send).toBeHidden();
        } finally {
          releaseResponse();
        }
        await expect(sendPage.getByText(answer, { exact: true })).toBeVisible();
        await expect(stop).toBeHidden();
        await expect(send.locator(".lucide-send")).toBeVisible();
        await expect(send).toBeDisabled();
        expect(calls).toBe(1);
        return "One question POST switched the paper plane to the stop control; the final reply restored the paper plane.";
      });
    } finally {
      await sendPage.close();
    }
  });
  const drawer = page.getByRole("dialog");
  const closeDrawer = () => drawer.locator('[data-picker-part="footer"]')
    .getByRole("button", { name: "关闭", exact: true }).click();
  await contract.step(contract.expectedIds("steps")[1], async () => {
    const newConversation=page.getByRole("button",{name:"新对话",exact:true});
    await expect(newConversation).toHaveCSS("background-color","rgb(255, 255, 255)");
    await expect(newConversation).toHaveCSS("color","rgb(25, 25, 25)");
    const actions = page.locator("[data-workbench-header-actions]");
    const search = actions.getByRole("button", {name:"搜索",exact:true});
    await expect(page.getByRole("textbox",{name:"搜索历史对话",exact:true})).toHaveCount(0);
    const row = await actions.getByRole("button").evaluateAll(elements => elements.map(el=>{const r=el.getBoundingClientRect(); return {y:r.y+r.height/2,width:r.width};}));
    expect(row).toHaveLength(2);
    expect(Math.abs(row[0].y-row[1].y)).toBeLessThanOrEqual(1);
    const newConversationBounds = await newConversation.boundingBox();
    expect(newConversationBounds!.width).toBeGreaterThan(row[0].width * 3);
    expect(newConversationBounds!.y).toBeGreaterThan(row[0].y);
    await expect(search.locator(".lucide-search")).toBeVisible();
    await search.click();
    const historySearch=page.locator("[data-workbench-history-search]");
    const searchInput=historySearch.getByRole("textbox");
    await expect(searchInput).toBeFocused();
    await expect(page.locator("button[data-radix-collection-item]").filter({hasText:"Header Search Beta"})).toBeVisible();
    await searchInput.fill("Alpha");
    await expect(page.locator("button[data-radix-collection-item]").filter({hasText:"Header Search Alpha"})).toBeVisible();
    await expect(page.locator("button[data-radix-collection-item]").filter({hasText:"Header Search Beta"})).toHaveCount(0);
    await searchInput.press("Escape");
    await expect(searchInput).toHaveCount(0);
    await expect(page.locator("button[data-radix-collection-item]").filter({hasText:"Header Search Beta"})).toBeVisible();
    await search.click();
    await searchInput.fill("Alpha");
    await historySearch.getByRole("button",{name:"取消",exact:true}).click();
    await expect(searchInput).toHaveCount(0);
    await expect(page.locator("button[data-radix-collection-item]").filter({hasText:"Header Search Beta"})).toBeVisible();
    await actions.getByRole("button",{name:"收起侧边栏",exact:true}).click();
    await expect(actions).toHaveCount(0);
    await page.getByRole("button",{name:"展开",exact:true}).click();
    await expect(actions).toBeVisible();
    await expect(page.locator("[data-composer-action-trigger]")).toHaveCount(0);
    const upload = page.getByRole("button", { name: "上传附件", exact: true });
    await expect(upload.locator(".lucide-paperclip")).toBeVisible();
    await expect(upload).toHaveText("上传附件");
    await expect(upload.locator("span")).toHaveClass("sr-only");
    expect(await upload.evaluate(el => !!el.nextElementSibling?.querySelector(".lucide-mic"))).toBe(true);
    await upload.hover();
    await expect(page.getByRole("tooltip")).toHaveText("上传附件");
    await expect(page.getByRole("tooltip")).toHaveAttribute("data-side", "bottom");
    await page.mouse.move(0, 0);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("tooltip")).toHaveCount(0);
    const voice = page.getByRole("button").filter({ has: page.locator(".lucide-mic") });
    await voice.locator("..").hover();
    await expect(page.getByRole("tooltip")).toHaveText("请配置语音识别模型");
    await expect(page.getByRole("tooltip")).toHaveAttribute("data-side", "bottom");
    const send = page.getByRole("button", { name: "发送", exact: true });
    const input = page.locator("[data-workbench-composer]");
    for (const control of [upload, voice, send]) {
      await expect(control).toHaveCSS("width", "32px");
      await expect(control).toHaveCSS("height", "32px");
      await expect(control.locator("svg")).toHaveCSS("width", "16px");
      await expect(control.locator("svg")).toHaveCSS("height", "16px");
    }
    const uploadBounds = (await upload.boundingBox())!;
    const voiceBounds = (await voice.boundingBox())!;
    const sendBounds = (await send.boundingBox())!;
    expect(Math.abs(uploadBounds.y - voiceBounds.y)).toBeLessThanOrEqual(1);
    expect(Math.abs(voiceBounds.y - sendBounds.y)).toBeLessThanOrEqual(1);
    expect(Math.abs((voiceBounds.x - uploadBounds.x - uploadBounds.width) - (sendBounds.x - voiceBounds.x - voiceBounds.width))).toBeLessThanOrEqual(1);
    await expect(send).toBeDisabled();
    await expect(send).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await expect(send).toHaveCSS("border-top-width", "0px");
    for (const name of ["执行模式", "智能体", "知识库", "技能"]) {
      const control = page.getByRole("button", { name, exact: true });
      await expect(control).toHaveCSS("font-size", "14px");
      await expect(control).toHaveCSS("font-weight", "400");
    }
    await expect(page.getByText("Fixture Model", { exact: true })).toHaveCSS("font-size", "14px");
    await expect(page.getByText("Fixture Model", { exact: true })).toHaveCSS("font-weight", "400");
    await page.getByRole("button", { name: "执行模式", exact: true }).click();
    const modeMenu = page.getByRole("dialog");
    for (const name of ["规划模式", "执行模式"]) {
      const option = modeMenu.getByRole("button", { name, exact: true });
      await expect(option).toHaveCSS("font-size", "14px");
      await expect(option).toHaveCSS("font-weight", "400");
      await expect(option).toHaveCSS("line-height", "20px");
    }
    await page.keyboard.press("Escape");
    await expect(modeMenu).toHaveCount(0);
    await page.mouse.move(0, 0);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("tooltip")).toHaveCount(0);
    await send.locator("..").hover();
    await expect(page.getByRole("tooltip")).toHaveText("发送");
    await expect(page.getByRole("tooltip")).toHaveAttribute("data-side", "bottom");
    await expect(send).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await input.fill("Draft only");
    await input.hover();
    await expect(send).toBeEnabled();
    await expect(send).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await send.hover();
    await expect(send).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await input.hover();
    await input.fill("");
    await expect(send).toBeDisabled();
    await expect(send).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    for (const name of ["智能体", "知识库", "技能"]) {
      await expect(page.getByRole("button", { name, exact: true })).toHaveText(name);
      await page.getByRole("button", { name, exact: true }).click();
      await expect(drawer).toBeVisible();
      await expect.poll(async () => {
        const bounds = await page.locator(".ant-drawer-content-wrapper:visible").boundingBox();
        return Math.round(bounds!.x + bounds!.width);
      }).toBe(page.viewportSize()!.width);
      const search = drawer.getByRole("searchbox");
      const searchBox = await search.boundingBox();
      const tagButton = await drawer.getByRole("button", { name: "标签筛选", exact: true }).boundingBox();
      expect(Math.abs(searchBox!.y + searchBox!.height / 2 - tagButton!.y - tagButton!.height / 2)).toBeLessThanOrEqual(1);
      expect(searchBox!.x + searchBox!.width).toBeLessThan(tagButton!.x);
      const list = drawer.locator("[data-resource-list]");
      const pager = drawer.locator("[data-resource-pagination]");
      const confirm = drawer.getByRole("button", { name: "确认", exact: true });
      const verifyLayout = async () => {
        await expect(list).toHaveCSS("overflow-y", "auto");
        await expect.poll(async () => {
          const l = (await list.boundingBox())!, p = (await pager.boundingBox())!;
          return Math.round(p.y - l.y - l.height);
        }).toBe(16);
        await expect.poll(async () => {
          const p = (await pager.boundingBox())!, c = (await confirm.boundingBox())!;
          return Math.round(c.y - p.y - p.height);
        }).toBe(16);
        expect((await list.boundingBox())!.height).toBeGreaterThan(80);
      };
      await verifyLayout();
      await expect(list.getByRole("button",{name:"编辑",exact:true})).toHaveCount(0);
      const options = list.getByRole("option");
      await expect(options).toHaveCount(pageSize);
      const accessibleNames = await options.evaluateAll(elements => elements.map(element => element.getAttribute("aria-label")));
      expect(accessibleNames.every(Boolean)).toBe(true);
      expect(new Set(accessibleNames).size).toBe(pageSize);
      await pager.getByRole("button", { name: "2", exact: true }).click();
      await expect(list.getByRole("option")).toHaveCount(1);
      await verifyLayout();
      await pager.getByRole("button", { name: "1", exact: true }).click();
      await expect(options).toHaveCount(pageSize);
      const pagerY = (await pager.boundingBox())!.y;
      await search.fill("no-such-resource-layout-check");
      await expect(list.getByRole("option")).toHaveCount(0);
      await verifyLayout();
      expect(Math.abs((await pager.boundingBox())!.y - pagerY)).toBeLessThanOrEqual(1);
      await search.fill("");
      if (name !== "知识库") {
        await drawer.getByRole("tab", { name: "仓库", exact: true }).click();
        await expect(list.getByRole("option")).toHaveCount(0);
        await verifyLayout();
        expect(Math.abs((await pager.boundingBox())!.y - pagerY)).toBeLessThanOrEqual(1);
        await drawer.getByRole("tab", { name: "我的", exact: true }).click();
      }
      await page.setViewportSize({ width: 1174, height: 650 });
      await verifyLayout();
      const smallPagerY = (await pager.boundingBox())!.y;
      const searchY = (await search.boundingBox())!.y;
      await expect(options).toHaveCount(pageSize);
      await expect.poll(() => list.evaluate(el => el.scrollHeight > el.clientHeight)).toBe(true);
      await list.evaluate(el => { el.scrollTop = el.scrollHeight; });
      expect(await list.evaluate(el => el.scrollTop)).toBeGreaterThan(0);
      expect(Math.abs((await pager.boundingBox())!.y - smallPagerY)).toBeLessThanOrEqual(1);
      expect(Math.abs((await search.boundingBox())!.y - searchY)).toBeLessThanOrEqual(1);
      await page.setViewportSize({ width: 1174, height: 1188 });
      await verifyLayout();
      await drawer.getByRole("button", { name: "标签筛选", exact: true }).click();
      await expect(page.locator(".ant-popover:visible").getByText("Business", { exact: true }).first()).toBeVisible();
      await drawer.getByRole("button", { name: "标签筛选", exact: true }).click();
      await closeDrawer();
      await expect(drawer).toHaveCount(0);
    }
  });
  await contract.step(contract.expectedIds("steps")[2], async () => {
    await contract.assertion(contract.expectedIds("assertions")[1], async () => {
      await page.getByRole("button", { name: "智能体", exact: true }).click();
      await drawer.getByRole("option", { name: "Internal Analyst", exact: true }).click();
      await closeDrawer();
      await expect(page.getByRole("button", { name: "智能体", exact: true })).toHaveText("智能体");
      await page.getByRole("button", { name: "智能体", exact: true }).click();
      await expect(drawer.getByRole("button",{name:"编辑",exact:true})).toHaveCount(0);
      await expect(drawer.getByRole("option", { name: "Internal Analyst", exact: true })).toHaveAttribute("aria-selected", "false");
      await drawer.getByRole("option", { name: "Internal Analyst", exact: true }).click();
      await drawer.getByRole("button", { name: "标签筛选", exact: true }).click();
      await page.locator(".ant-popover:visible").getByRole("combobox").last().click();
      await page.locator(".ant-select-dropdown:visible").getByText("Finance", { exact: true }).click();
      await expect.poll(() => state.filters.length).toBeGreaterThan(0);
      await expect.poll(async () => {
        const values = await page.locator(".ant-popover:visible .ant-select").last().boundingBox();
        const options = await page.locator(".ant-select-dropdown:visible").boundingBox();
        return options!.y - values!.y - values!.height;
      }).toBeGreaterThanOrEqual(-1);
      expect(state.filters[0].resource_ids).toEqual(Array.from({ length: resourceCount }, (_, i) => String(7 + i)));
      await expect(drawer.getByRole("option", { name: "Internal Analyst", exact: true })).toHaveAttribute("aria-selected", "true");
      await drawer.getByRole("tab", { name: "仓库", exact: true }).click();
      await expect(drawer.getByRole("tab", { name: "我的", exact: true })).toBeVisible();
      await drawer.getByRole("tab", { name: "我的", exact: true }).click();
      await drawer.getByRole("button", { name: "确认", exact: true }).click();
      await expect(drawer).toHaveCount(0);
      await expect(page.getByRole("button", { name: "智能体", exact: true })).toHaveText("智能体1");

      await page.getByRole("button", { name: "技能", exact: true }).click();
      await expect(drawer.getByRole("option", { name: "Invoice Skill", exact: true })).toBeVisible();
      await drawer.getByRole("tab", { name: "仓库", exact: true }).click();
      await expect(drawer.getByRole("tab", { name: "我的", exact: true })).toBeVisible();
      await closeDrawer();
      await expect(drawer).toHaveCount(0);
      await page.setViewportSize({ width: 760, height: 900 });
      await page.getByRole("button", { name: "知识库", exact: true }).click();
      await expect(drawer.getByRole("option", { name: "Company Docs", exact: true })).toBeVisible();
      const width = await drawer.evaluate(el => el.getBoundingClientRect().width);
      expect(Math.round(width)).toBeLessThanOrEqual(760);
      await closeDrawer();
    });
    expect(state.writes).toEqual([]);
    await expect(page.getByText("A2A", { exact: true })).toHaveCount(0);
  });
});
