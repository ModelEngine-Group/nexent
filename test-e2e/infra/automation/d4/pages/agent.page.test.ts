// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, test } from "playwright/test";
import { AgentPage } from "./agent.page";

for (const status of [422, 500, 200]) {
  test(`Debug handles HTTP ${status} before waiting for an answer`, async ({ page }) => {
    await page.route("https://agent.test/", route => route.fulfill({
      contentType: "text/html; charset=utf-8",
      body: `
        <div data-testid="agent-debug-panel">
          <textarea aria-label="对话输入"></textarea>
          <button>发送</button>
        </div>
        <script>
          document.querySelector("button").onclick = async function () {
            const response = await fetch("/api/agent/run", { method: "POST" });
            if (!response.ok) return;
            const answer = await response.text();
            this.insertAdjacentHTML("afterend", '<div data-slot="aui_assistant-message-root">' +
              '<div data-citation-index-map><p class="aui-md">' + answer + '</p></div></div>');
          };
        </script>`,
    }));
    await page.route("**/api/agent/run", route => route.fulfill({ status, body: "NX-92831" }));
    await page.goto("https://agent.test/");
    const answer = new AgentPage(page).sendDebug("question", "NX-92831");
    if (status === 200) {
      await expect(answer).resolves.toBe("NX-92831");
    } else {
      await expect(answer).rejects.toThrow(`agent debug stream returned HTTP ${status}`);
    }
  });
}
