// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";

export function modelChoice(option, model) {
  // DSH v0.2.3 represents exact routes as opaque [provider, model] JSON strings.
  // A broker may return this wire ID directly or a DeepSeek model ID.
  const officialRoute = JSON.stringify(["deepseek-official", model]);
  for (const group of option?.options ?? []) {
    for (const entry of group.options ?? [group]) {
      if (entry.value === model || entry.value === officialRoute) return entry.value;
    }
  }
  throw new Error("Configured model is not advertised by ACP");
}

export class AcpClient {
  constructor({ command = "dsh", args = ["--profile", "acp"], workspace, env, onUpdate }) {
    this.workspace = workspace;
    this.pending = new Map();
    this.loaded = new Set();
    this.nextId = 1;
    this.dead = false;
    this.onUpdate = onUpdate;
    this.process = spawn(command, args, {
      cwd: workspace, env, stdio: ["pipe", "pipe", "inherit"],
    });
    const fail = () => {
      this.dead = true;
      for (const { reject } of this.pending.values()) reject(new Error("ACP process unavailable"));
      this.pending.clear();
    };
    this.process.on("error", fail);
    this.process.on("close", fail);
    this.process.stdin.on("error", fail);
    createInterface({ input: this.process.stdout }).on("line", line => {
      try {
        this.receive(JSON.parse(line));
      } catch {
        this.process.kill();
        fail();
      }
    });
    this.ready = this.request("initialize", { protocolVersion: 1, clientCapabilities: {} }, 30000)
      .then(result => {
        if (result.protocolVersion !== 1) throw new Error("Unsupported ACP protocol");
      });
    // The process can fail during startup before the first HTTP request arrives.
    this.ready.catch(() => this.process.kill());
  }

  write(frame) {
    if (this.dead || this.process.stdin.destroyed) throw new Error("ACP process unavailable");
    this.process.stdin.write(JSON.stringify({ jsonrpc: "2.0", ...frame }) + "\n");
  }

  receive(frame) {
    if (frame.method === "session/update") {
      this.onUpdate(frame.params.sessionId, frame.params.update);
    } else if (frame.method && frame.id !== undefined) {
      if (frame.method === "session/request_permission") {
        const reject = frame.params.options.find(option => option.kind === "reject_once");
        const outcome = reject ? { outcome: "selected", optionId: reject.optionId } : { outcome: "cancelled" };
        this.write({ id: frame.id, result: { outcome } });
      } else {
        this.write({ id: frame.id, error: { code: -32601, message: "Unsupported client method" } });
      }
    } else if (frame.id !== undefined) {
      const call = this.pending.get(frame.id);
      if (!call) return;
      this.pending.delete(frame.id);
      if (frame.error) call.reject(new Error("ACP request failed"));
      else call.resolve(frame.result);
    }
  }

  async request(method, params, timeout = 0) {
    const id = this.nextId++;
    let timer;
    try {
      return await new Promise((resolve, reject) => {
        this.pending.set(id, { resolve, reject });
        this.write({ method, id, params });
        if (timeout) timer = setTimeout(() => reject(new Error("ACP control timeout")), timeout);
      });
    } finally {
      clearTimeout(timer);
      this.pending.delete(id);
    }
  }

  async open(savedId, model) {
    await this.ready;
    if (savedId && this.loaded.has(savedId)) return savedId;
    const params = { cwd: this.workspace, mcpServers: [] };
    const result = savedId
      ? await this.request("session/resume", { ...params, sessionId: savedId }, 30000)
      : await this.request("session/new", params, 30000);
    const sessionId = savedId || result.sessionId;
    if (typeof sessionId !== "string" || !sessionId) throw new Error("Invalid ACP session");
    if (model) {
      const option = result.configOptions?.find(item => item.id === "model");
      const value = modelChoice(option, model);
      if (value !== option.currentValue) {
        await this.request("session/set_config_option", { sessionId, configId: "model", value }, 30000);
      }
    }
    this.loaded.add(sessionId);
    return sessionId;
  }

  prompt(sessionId, text) {
    return this.request("session/prompt", { sessionId, prompt: [{ type: "text", text }] });
  }

  cancel(sessionId) {
    this.write({ method: "session/cancel", params: { sessionId } });
  }

  async close() {
    if (this.dead) return;
    const closed = once(this.process, "close").catch(() => {});
    this.process.stdin.end();
    const grace = await Promise.race([closed.then(() => true), delay(2000, false, { ref: false })]);
    if (!grace) {
      this.process.kill("SIGKILL");
      await closed;
    }
  }
}
