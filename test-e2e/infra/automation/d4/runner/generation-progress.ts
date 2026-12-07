// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { Page, Response } from "playwright/test";
import { writeFileSync } from "node:fs";

interface RunEvent {
  type: string;
  content?: unknown;
  tool_name?: unknown;
  tool_arguments?: unknown;
}

export function readRunEvents(body: string): RunEvent[] {
  const events: RunEvent[] = [];
  for (const frame of body.split(/\r?\n\r?\n/)) {
    const data = frame.split(/\r?\n/).filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart()).join("\n");
    if (!data || data === "[DONE]") continue;
    try {
      let event = JSON.parse(data);
      if (typeof event === "string") event = JSON.parse(event);
      if (typeof event?.type === "string") events.push(event);
    } catch {
      // Skip frames without a decodable product event.
    }
  }
  return events;
}

function runStreamError(events: RunEvent[]): string | null {
  const errors = events.filter((event) => event.type === "error");
  if (errors.some((event) => event.content === "模型服务 TLS 连接或证书校验失败。"
    || event.content === "The model service TLS connection failed.")) {
    return "model service TLS connection or certificate verification failed";
  }
  return errors.length ? "the run stream returned an error event" : null;
}

export function assertSuccessfulRunStream(body: string, step: string): RunEvent[] {
  const events = readRunEvents(body);
  const failure = runStreamError(events);
  if (failure) {
    const error = new Error(`${step}: ${failure}`);
    error.name = "ProductFailure";
    throw error;
  }
  return events;
}

// Persist only classifications; generated text, headers and credentials are excluded.
export function generationFailure(status: number, body: string): string | null {
  if (status !== 200) return `generation HTTP ${status}`;
  for (const event of readRunEvents(body)) {
    if (event.type === "error") return "generation SSE error event";
    if (event.type === "final_answer" && /^\*?模型返回了空内容。\*?$/.test(String(event.content || "").trim())) {
      return "generation completed with empty model output; provider/adaptation root cause requires review";
    }
  }
  return null;
}

export function watchGeneration(page: Page, evidencePath: string) {
  let failure: string | null = null;
  let active = true;
  const onResponse = async (response: Response) => {
    const path = new URL(response.url()).pathname;
    if (response.request().method() !== "POST" || !/\/(?:nl2agent|agent)\/run$/.test(path)) return;
    try {
      const reason = generationFailure(response.status(), await response.text());
      if (active && reason) {
        failure = reason;
        writeFileSync(evidencePath, JSON.stringify({ http_status: response.status(), reason,
          path, finished_at: new Date().toISOString() }, null, 2) + "\n");
      }
    } catch {
      // An interrupted stream is not proof of empty output. Existing timeout
      // and browser network evidence retain transport failures independently.
    }
  };
  page.on("response", onResponse);
  return {
    check() {
      if (failure) {
        const error = new Error(failure);
        error.name = "ProductFailure"; // observed business failure, not a causal attribution
        throw error;
      }
    },
    close() { active = false; page.off("response", onResponse); },
  };
}

export async function waitForGenerationProgress(
  page: Page, watcher: { check(): void }, ready: () => Promise<boolean>, timeout: number,
): Promise<void> {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    watcher.check();
    if (await ready()) { watcher.check(); return; }
    await page.waitForTimeout(200);
  }
  watcher.check();
  const error = new Error(`generation did not reach its required next stage within ${timeout}ms`);
  error.name = "TimeoutError";
  throw error;
}
