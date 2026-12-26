// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey, readFixtureConfig } from "../../infra/automation/d4/runner/journey";
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync, unlinkSync, existsSync } from "node:fs";
import { join } from "node:path";
import { randomUUID } from "node:crypto";

journey(
  "JIUWEN-CREATOR-RESOURCES-D4-001",
  async ({ page, expect, contract }) => {
    const config = readFixtureConfig("NEXENT_REAL_CREATOR_RESOURCES_CONFIG");
    const container = config.container || "nexent-management";
    const target =
      "/tmp/creator_resources_" + randomUUID().replaceAll("-", "").slice(0, 12);
    const privateState = join(contract.caseDir, "private-state.json");
    const base = process.env.NEXENT_BASE_URL || "http://127.0.0.1:3000";
    const docker = (...args: string[]) =>
      execFileSync("docker", args, { encoding: "utf8", timeout: 120000 });
    const fixture = (mode: string, ...args: unknown[]) =>
      JSON.parse(
        docker(
          "exec",
          "-e",
          "PYTHONPATH=/opt:/opt/backend",
          container,
          "/opt/backend/.venv/bin/python",
          target + ".py",
          mode,
          target + ".json",
          ...args.map(String),
        )
          .trim()
          .split(/\r?\n/)
          .at(-1)!,
      );
    docker(
      "cp",
      join(
        process.env.NEXENT_REPO!,
        "test-e2e/cases/JIUWEN-CREATOR-RESOURCES-D4-001/fixture.py",
      ),
      container + ":" + target + ".py",
    );
    let setup = false,
      state: any,
      cid = 0,
      runs = 0,
      audit: any;
    let recommended = false,
      completed = false,
      history = false,
      cleaned: any;
    const streams: any[] = [];
    page.on("request", (r) => {
      if (r.method() === "POST" && r.url().includes("/nl2agent/run")) runs++;
    });
    contract.deferCleanup(async () => {
      try {
        const result = setup
          ? fixture("cleanup")
          : cleaned || { cleanup: true, original_history_unchanged: true };
        writeFileSync(
          join(contract.caseDir, "cleanup.json"),
          JSON.stringify(result),
        );
        expect(result.cleanup).toBe(true);
        expect(result.original_history_unchanged).toBe(true);
      } finally {
        if (existsSync(privateState)) unlinkSync(privateState);
        docker(
          "exec",
          container,
          "/opt/backend/.venv/bin/python",
          "-c",
          `from pathlib import Path;Path('${target}.py').unlink(missing_ok=True)`,
        );
      }
    });
    await contract.precondition(
      contract.expectedIds("preconditions")[0],
      async () => {
        fixture("setup", config.auth_source_agent_id, config.skill_name || "");
        setup = true;
        docker("cp", container + ":" + target + ".json", privateState);
        state = JSON.parse(readFileSync(privateState, "utf8"));
        await page.context().addCookies([
          {
            name: "nexent_access_token",
            value: state.access_token,
            url: base,
            httpOnly: true,
            sameSite: "Lax",
            expires: state.expires_at,
          },
          {
            name: "nexent_token_expires_at",
            value: String(state.expires_at),
            url: base,
            sameSite: "Lax",
            expires: state.expires_at,
          },
        ]);
        const deployment = await page.request.get(base + "/api/tenant_config/deployment_version", {
          headers: { Authorization: `Bearer ${state.access_token}` },
        });
        expect(deployment.ok()).toBe(true);
        expect((await deployment.json()).agent_core).toBe("jiuwen");
      },
    );
    // Read a copy as chunks arrive. Chromium may evict a long SSE body
    // before Playwright can fetch it with Network.getResponseBody.
    type Capture = { events: any[]; done: boolean; failure?: string };
    let active: Capture | undefined;
    await page.exposeFunction("__creatorStream", (kind: string, data: string) => {
      if (!active || active.done) return;
      if (kind === "data") {
        try {
          active.events.push(JSON.parse(data));
        } catch {
          active.failure = "Invalid JSON in creator SSE event";
        }
      } else if (kind === "error") {
        active.failure = "Creator SSE reader failed";
      } else {
        active.done = true;
      }
    });
    await page.addInitScript(() => {
      const original = window.fetch.bind(window);
      window.fetch = async (input, init) => {
        const response = await original(input, init);
        const method = init?.method ?? (input instanceof Request ? input.method : "GET");
        if (method.toUpperCase() === "POST" && response.url.includes("/nl2agent/run") && response.ok) {
          const emit = (window as any).__creatorStream;
          const reader = response.clone().body?.pipeThrough(new TextDecoderStream()).getReader();
          void (async () => {
            if (!reader) throw new Error("Missing SSE body");
            let buffer = "";
            for (;;) {
              const { done, value } = await reader.read();
              const lines = (buffer + (value ?? "")).split(/\r?\n/);
              buffer = done ? "" : lines.pop()!;
              for (const line of lines) {
                if (!line.startsWith("data:")) continue;
                const data = line.slice(5).trim();
                if (data === "[DONE]") {
                  void reader.cancel();
                  return emit("done", "");
                }
                if (data) await emit("data", data);
              }
              if (done) return emit("done", "");
            }
          })().catch(() => emit("error", ""));
        }
        return response;
      };
    });
    const pending = () => {
      active = { events: [], done: false };
      return page.waitForResponse(
        (r) => r.request().method() === "POST" && r.url().includes("/nl2agent/run"),
        { timeout: 30000 },
      );
    };
    const receive = async (promise: ReturnType<typeof pending>) => {
      const response = await promise;
      expect(response.ok()).toBe(true);
      cid ||= response.request().postDataJSON().conversation_id ||
        Number(response.headers()["conversation_id"]);
      const capture = active!;
      await expect.poll(() => capture.done || !!capture.failure, {
        timeout: 480000, message: "Waiting for creator SSE completion",
      }).toBe(true);
      if (capture.failure) throw new Error(capture.failure);
      const { events } = capture;
      expect(events.length, "Empty creator SSE response").toBeGreaterThan(0);
      expect(events.filter((e) => e.type === "error"), "Creator returned an SSE error").toEqual([]);
      streams.push(...events);
      return events;
    };
    const parse = (v: any) => (typeof v === "string" ? JSON.parse(v) : v);
    const nl2aCards = (events: any[]) =>
      events
        .filter((e) => e.type === "nl2a")
        .map((e) => parse(e.content));
    const resourceCards = (cards: any[]) =>
      cards.filter((card) => card.subtype === "requirement_resources");
    const findTargetSkill = (card: any) =>
      card.resources.find(
        (resource: any) =>
          resource.candidate.resource_type === "skill" &&
          resource.candidate.candidate_ref === state.skill.ref,
      );
    const query = () =>
      `请创建智能体 ${state.name}，标记 ${state.marker}。只绑定当前已有 Skill「${state.skill.name}」（${state.skill.ref}），不安装新资源，不使用其他工具或知识库。用途：${state.skill.description}。请完成必要的澄清，实际搜索并核验这个已有 Skill，在资源卡里推荐它，等我绑定并点击继续后再生成提示词。`;
    const steps = contract.expectedIds("steps");
    await contract.step(steps[0], async () => {
      await page.goto(base + "/zh/workbench");
      await page
        .getByRole("button", { name: "智能体创建", exact: true })
        .click();
      await page.getByRole("textbox").last().fill(query());
      let next = pending();
      await page.getByRole("button", { name: "发送", exact: true }).click();
      let events = await receive(next);
      const firstCards = nl2aCards(events);
      if (
        resourceCards(firstCards).length === 0 &&
        firstCards.some((card) => card.subtype === "requirement_clarification")
      ) {
        const card = page
          .locator("[data-slot='aui-requirement-clarification']")
          .last();
        await expect(card).toBeVisible();
        for (const field of await card.locator("fieldset").all()) {
          for (const text of await field.locator("textarea").all())
            await text.fill(query());
          if (await field.getByRole("radio").count())
            await field.getByRole("radio").first().check();
          if (await field.getByRole("checkbox").count())
            await field.getByRole("checkbox").first().check();
        }
        next = pending();
        await card.getByRole("button", { name: "提交", exact: true }).click();
        events = await receive(next);
      }
      const payload = resourceCards(nl2aCards(events)).at(-1);
      expect(payload, "Expected the verified resource card in the SSE response").toBeDefined();
      expect(payload.protocol_version).toBe(2);
      const selected = findTargetSkill(payload);
      expect(selected).toMatchObject({
        recommendation: "recommended",
        is_bound: false,
      });
      expect(selected.config).toEqual([]);
      expect(
        streams.some(
          (e) =>
            e.type === "tool" && e.tool_name === "nl2a_discover_requirements",
        ),
        "Expected the native requirement discovery tool to search for candidates",
      ).toBe(true);
      const verifications = streams.filter(
        (e) => e.type === "tool" && e.tool_name === "nl2a_verify_requirements",
      );
      expect(
        verifications.some((e) => {
          const args = parse(e.tool_arguments);
          return args.checks?.some(
            (check: any) =>
              check.accepted?.includes(state.skill.ref) &&
              check.assessments?.some(
                (assessment: any) =>
                  assessment.candidate_ref === state.skill.ref &&
                  assessment.satisfies === true,
              ),
          );
        }),
        "Expected native verification to accept the target Skill",
      ).toBe(true);
      await expect(
        page.locator(`[data-resource-ref="${state.skill.ref}"]`),
      ).toBeVisible();
      audit = fixture("audit", cid);
      expect(payload.agent_id).toBe(audit.target_id);
      expect(audit.bindings).toEqual([]);
      recommended = true;
    });
    await contract.step(steps[1], async () => {
      for (const row of await page.locator("[data-resource-ref]").all()) {
        const checkbox = row.getByRole("checkbox");
        if (await checkbox.count())
          await checkbox.setChecked(
            (await row.getAttribute("data-resource-ref")) === state.skill.ref,
          );
      }
      await page.getByRole("button", { name: /绑定所选资源/ }).click();
      await expect(
        page.getByRole("button", { name: "继续", exact: true }),
      ).toBeEnabled();
      audit = fixture("audit", cid);
      expect(audit.bindings).toEqual([
        { skill_id: state.skill.id, enabled: true, config_values: {} },
      ]);
      const next = pending();
      await page.getByRole("button", { name: "继续", exact: true }).click();
      const events = await receive(next);
      expect(
        events.some(
          (e) =>
            e.type === "nl2a_state" &&
            parse(e.content).event === "agent_generation_completed" &&
            parse(e.content).agent_id === audit.target_id,
        ),
      ).toBe(true);
      const result = page.locator('[data-slot="agent-creation-result"]');
      await expect(result).toHaveCount(1);
      await expect(result).toHaveAttribute(
        "href",
        `/zh/agents/${audit.target_id}`,
      );
      completed = true;
    });
    await contract.step(steps[2], async () => {
      const before = fixture("audit", cid);
      const count = runs;
      for (let i = 0; i < 2; i++) {
        if (i === 0) await page.goto(`${base}/zh/workbench?thread_id=${cid}`);
        else await page.reload();
        await expect(
          page.locator('[data-slot="agent-creation-result"]'),
        ).toHaveAttribute("href", `/zh/agents/${audit.target_id}`);
        const after = fixture("audit", cid);
        expect(after.bindings).toEqual(before.bindings);
        expect(after.units_hash).toBe(before.units_hash);
        expect(after.messages_hash).toBe(before.messages_hash);
        const response = await page.request.get(
          `${base}/api/conversation/${cid}`,
        );
        expect(response.ok()).toBe(true);
        const parts = (await response.json()).data[0].message
          .filter((m: any) => m.role === "assistant")
          .flatMap((m: any) => m.message);
        expect(parts.filter((p: any) => p.type === "error")).toEqual([]);
        expect(
          resourceCards(nl2aCards(parts)).map(
            (card) => findTargetSkill(card)?.config,
          ),
        ).toContainEqual([]);
        expect(runs).toBe(count);
      }
      history = true;
      await page.screenshot({
        path: join(contract.caseDir, "bound-history.png"),
        fullPage: true,
      });
      cleaned = fixture("cleanup");
      setup = false;
      expect(cleaned.owned_conversations).toBe(1);
      expect(cleaned.owned_drafts).toBe(1);
    });
    await contract.assertion(contract.expectedIds("assertions")[0], async () =>
      expect(recommended).toBe(true),
    );
    await contract.assertion(contract.expectedIds("assertions")[1], async () =>
      expect(completed).toBe(true),
    );
    await contract.assertion(
      contract.expectedIds("assertions")[2],
      async () => {
        expect(history).toBe(true);
        expect(cleaned.original_history_unchanged).toBe(true);
      },
    );
  },
);
