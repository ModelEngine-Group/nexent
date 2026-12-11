// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { EventEmitter } from "node:events";
import { RpcError } from "./receipts.mjs";

export class HostedAgent {
  constructor(receipts, acp, model) {
    this.store = receipts;
    this.acp = acp;
    this.model = model;
    this.active = new Map();
    this.sessions = new Map();
    this.changes = new EventEmitter();
  }

  update(sessionId, update) {
    const active = this.sessions.get(sessionId);
    if (!active) return;
    let event;
    if (update.sessionUpdate === "agent_message_chunk" && update.content?.type === "text") {
      if (!update.content.text) return;
      // Bound every persisted event and preserve surrogate pairs across chunks.
      const parts = update.content.text.match(/.{1,16384}/gsu);
      for (const text of parts) this.store.append(active.id, { kind: "answer", text });
      active.answered = true;
      this.changes.emit(active.id);
      return;
    } else if (["tool_call", "tool_call_update"].includes(update.sessionUpdate)) {
      // A title may contain command arguments and file paths. Expose only the ACP tool kind.
      event = { kind: "tool", name: update.kind || "tool", status: update.status || "pending" };
    } else {
      return;
    }
    this.store.append(active.id, event);
    this.changes.emit(active.id);
  }

  submit(context, message, text) {
    const { task, created } = this.store.submit(context, message, text);
    if (created) {
      const active = { id: task.id, session: null, cancelled: false, answered: false };
      this.active.set(task.id, active);
      active.done = this.execute(active, context, text);
    }
    return task;
  }

  async execute(active, context, text) {
    let status = "failed";
    let diagnostic = "";
    try {
      const saved = this.store.session(context);
      const session = await this.acp.open(saved, this.model);
      if (!saved) this.store.saveSession(context, session);
      active.session = session;
      this.sessions.set(session, active);
      if (active.cancelled) {
        status = "stopped";
      } else {
        const result = await this.acp.prompt(session, text);
        if (result.stopReason === "cancelled") status = "stopped";
        else if (result.stopReason === "end_turn" && active.answered) status = "completed";
        else diagnostic = "Harness ended without a complete answer.";
      }
    } catch {
      diagnostic = "Harness execution was interrupted or rejected.";
    } finally {
      if (active.session) this.sessions.delete(active.session);
      this.active.delete(active.id);
      this.store.finish(active.id, status, diagnostic);
      this.changes.emit(active.id);
    }
  }

  cancel(id) {
    this.store.get(id);
    const active = this.active.get(id);
    if (active && !active.cancelled) {
      active.cancelled = true;
      if (active.session) this.acp.cancel(active.session);
    }
    return this.store.get(id);
  }

  resolve(context, message) {
    const task = this.store.lookup(context, message);
    return task ? { state: "accepted", taskId: task.id } : { state: "missing" };
  }

  get(id) {
    return this.store.get(id);
  }

  read(id, after, limit) {
    if (!Number.isSafeInteger(after) || after < 0 || !Number.isSafeInteger(limit) || limit < 1 || limit > 256) {
      throw new RpcError(-32602, "Invalid event cursor or limit");
    }
    return this.store.read(id, after, limit);
  }

  async close() {
    const pending = [...this.active.values()].map(task => task.done);
    await this.acp.close();
    await Promise.allSettled(pending);
  }
}
