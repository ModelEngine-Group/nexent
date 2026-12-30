// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import { appPath, testAssetPath } from "../../infra/automation/d4/runner/runtime-config";
import { loginCurrent } from "../../infra/automation/d4/runner/sessions";
import { resolveReadyAsset } from "../../infra/automation/d4/runner/assets";
import { ChatPage } from "../../infra/automation/d4/pages/chat.page";

const root = () => process.env.TEST_ROOT || "";
const spokenDigits = "零一二三四五六七八九";
// Allow provider variation on the brand name while requiring the full number separately.
const maxCer = 0.30;

function normalizeTranscript(text: string): string {
  return text.normalize("NFKC").toLowerCase()
    .replace(/[零一二三四五六七八九]/g, digit => String(spokenDigits.indexOf(digit)))
    .replace(/[\s\p{P}]/gu, "");
}

function characterErrorRate(reference: string, transcript: string): number {
  const expected = Array.from(reference);
  const actual = Array.from(transcript);
  let previous = Array.from({ length: actual.length + 1 }, (_, index) => index);
  for (const [index, character] of expected.entries()) {
    const current = [index + 1];
    for (const [position, received] of actual.entries()) {
      current.push(Math.min(previous[position + 1] + 1, current[position] + 1,
        previous[position] + Number(character !== received)));
    }
    previous = current;
  }
  return previous[actual.length] / expected.length;
}

journey("PW-MEDIA-STT-01", async (context) => {
  const { page, expect, contract } = context;
  const chat = new ChatPage(page);
  const wav = process.env.NEXENT_TEST_STT_WAV || join(root(), "assets", "audio", "stt_zh_number.wav");
  const oracle = JSON.parse(readFileSync(testAssetPath("assets/expected/stt_expected.json"), "utf8"));
  const keywords = oracle.required_keywords as string[];
  const reference = normalizeTranscript(oracle.transcript_hint);
  expect(keywords.length).toBeGreaterThan(0);
  expect(reference.length).toBeGreaterThan(0);
  let agent = "";
  let transcript = "";
  let normalizedTranscript = "";
  let conversationId = 0;
  contract.deferCleanup(async () => { if (conversationId) await chat.deleteConversationById(conversationId); });
  const sttSocketEvents: string[] = [];
  page.on("websocket", (socket) => {
    if (!/dashscope|api-ws|realtime|\/stt/i.test(socket.url())) return;
    sttSocketEvents.push(`opened:${socket.url().replace(/[?].*$/, "")}`);
    socket.on("framereceived", ({ payload }) => {
      const safePayload = typeof payload === "string" ? payload.slice(0, 800) : `<binary:${payload.byteLength}>`;
      sttSocketEvents.push(`received:${safePayload}`);
    });
    socket.on("socketerror", (error) => sttSocketEvents.push(`error:${String(error).slice(0, 500)}`));
    socket.on("close", () => sttSocketEvents.push("closed"));
  });
  await executeFixedScenario(context, {
    preconditions: [
      async () => {
        if (process.env.NEXENT_TEST_STT_READY === "0") {
          const error = new Error(process.env.NEXENT_TEST_STT_FAILURE || "configured STT dependency is unavailable") as Error & { dependencyCaseId?: string };
          error.name = "DependencyFailure";
          error.dependencyCaseId = "D0-STT";
          throw error;
        }
        expect(existsSync(wav)).toBe(true);
        return `real WAV fixture exists: ${wav}`;
      },
      async () => { expect(process.env.NEXENT_TEST_BROWSER_FAKE_AUDIO || "").toBe(wav); return "browser fake-audio capture is explicitly bound to the fixed WAV"; },
      async () => { agent = resolveReadyAsset("agents", "d4_chat_display_name", "PW-MEDIA-STT-01"); return `READY published real-LLM Agent ${agent}`; },
    ],
    steps: [
      async () => { await loginCurrent(page, "tenant_a_admin"); await page.goto(appPath("/models")); await expect(page.getByRole("combobox", { name: "语音识别模型", exact: true })).toBeVisible(); return "STT model configuration page is present after real connectivity preflight"; },
      async () => { await chat.openAgent(agent); return `opened /newchat with ${agent}`; },
      async () => { const mic = page.locator("button:has(svg.lucide-mic)"); await expect(mic).toBeVisible(); await expect(mic).toBeEnabled(); await mic.click(); return "opened the Composer voice input through its real Mic icon button"; },
      async () => {
        await expect(page.locator("button:has(svg.lucide-mic-off)")).toBeVisible({ timeout: 60000 });
        const marker = /9\D*2\D*8\D*3\D*1|九\D*二\D*八\D*三\D*一/;
        await expect.poll(() => sttSocketEvents.filter(event => event.startsWith("received:")).join("\n"), { timeout: 120000 }).toMatch(marker);
        // A received final frame can precede its React composer update. Do not
        // stop capture on an older non-empty but truncated transcription.
        try {
          await chat.expectComposerText(marker, 120_000);
        } catch {
          writeFileSync(join(contract.caseDir, "stt-websocket.json"), JSON.stringify(sttSocketEvents, null, 2), "utf8");
          const received = await chat.composerText();
          const failure = new Error(`real STT wire returned the complete 92831 marker but Composer did not apply it within 120000ms without stopping capture; value=${JSON.stringify(received)}; evidence=stt-websocket.json`);
          failure.name = "ProductFailure";
          throw failure;
        }
        return `real STT wire and Composer both received the fixed WAV number marker: ${wav}`;
      },
      async () => { const stop = page.locator("button:has(svg.lucide-mic-off)"); if (await stop.isVisible()) await stop.click(); await expect(page.locator("button:has(svg.lucide-mic)")).toBeEnabled(); try { await expect.poll(async () => chat.composerText(), { timeout: 180_000 }).not.toBe(""); } catch { throw new Error(`STT returned no Composer text; websocket evidence=${JSON.stringify(sttSocketEvents)}`); } transcript = await chat.composerText(); return `transcription completed: ${transcript}; websocket events=${sttSocketEvents.length}`; },
      async () => {
        normalizedTranscript = normalizeTranscript(transcript);
        const missing = keywords.filter(keyword => !normalizedTranscript.includes(keyword));
        if (missing.length) {
          const error = new Error(`STT Composer transcript is missing ${missing.join(", ")}: ${JSON.stringify(transcript)}`);
          error.name = "ProductFailure";
          throw error;
        }
        return "transcript contains the required keywords from stt_expected.json";
      },
      async () => {
        const expectedUserCount = (await chat.userMessages().count()) + 1;
        const run = page.waitForResponse(r => r.request().method() === "POST" && r.url().includes("/api/agent/run") && (r.headers()["content-type"] || "").includes("text/event-stream"));
        await page.getByRole("button", { name: "发送", exact: true }).click();
        const response = await run;
        await chat.trackRunResponse(response, expectedUserCount);
        const sent = response.request().postDataJSON();
        conversationId = chat.currentConversationId();
        expect(Number.isInteger(conversationId) && conversationId > 0).toBe(true);
        expect(sent?.query?.trim()).toBe(transcript.trim());
        await chat.waitForCompletion();
        return "transcribed text was sent and Chat completed with its server conversation id captured for cleanup";
      },
      async () => { await page.locator("button:has(svg.lucide-mic)").click(); await expect(page.locator("button:has(svg.lucide-mic-off)")).toBeVisible(); await page.locator("button:has(svg.lucide-mic-off)").click(); await expect(page.locator("button:has(svg.lucide-mic)")).toBeEnabled(); return "voice input reopened and returned to an enabled Mic state without a stale session"; },
    ],
    assertions: [
      async () => {
        for (const keyword of keywords) expect(normalizedTranscript).toContain(keyword);
        const cer = characterErrorRate(reference, normalizedTranscript);
        expect(cer, `CER for ${JSON.stringify(transcript)} (reference: ${oracle.transcript_hint})`).toBeLessThanOrEqual(maxCer);
        return `the real STT produced all required keywords with CER ${cer.toFixed(3)} (limit ${maxCer})`;
      },
      async () => { await expect(chat.userMessages().last()).toContainText(transcript.trim()); return "the sent user message contains the transcript"; },
      async () => { await expect(page.locator("button:has(svg.lucide-mic)")).toBeEnabled(); return "voice connection terminated and Composer is not hung"; },
    ],
  });
});

