// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { createHash, randomUUID } from "node:crypto";
import { DatabaseSync } from "node:sqlite";

const TERMINAL = new Set(["completed", "stopped", "failed"]);

export class RpcError extends Error {
  constructor(code, message, data) {
    super(message);
    this.code = code;
    this.data = data;
  }
}

export class Receipts {
  constructor(filename) {
    this.db = new DatabaseSync(filename);
    this.db.exec(`
      PRAGMA journal_mode=WAL;
      PRAGMA synchronous=FULL;
      CREATE TABLE IF NOT EXISTS sessions(context TEXT PRIMARY KEY, acp_id TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS tasks(
        id TEXT PRIMARY KEY, context TEXT NOT NULL, message TEXT NOT NULL, digest TEXT NOT NULL,
        status TEXT NOT NULL, UNIQUE(context,message));
      CREATE UNIQUE INDEX IF NOT EXISTS one_active_task ON tasks(context) WHERE status='working';
      CREATE TABLE IF NOT EXISTS events(
        task TEXT NOT NULL, seq INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(task,seq));
    `);
    if (!this.db.prepare("PRAGMA table_info(tasks)").all().some(col => col.name === "closed_at")) {
      this.db.exec("ALTER TABLE tasks ADD COLUMN closed_at INTEGER");
      this.db.prepare("UPDATE tasks SET closed_at=? WHERE status!='working'").run(Date.now());
    }
    // A process restart loses the prompt receipt on stdio. Never submit that prompt again.
    for (const row of this.db.prepare("SELECT id FROM tasks WHERE status='working'").all()) {
      this.finish(row.id, "failed", "Execution interrupted. Review the workspace before starting a new task.");
    }
  }

  submit(context, message, text) {
    const digest = createHash("sha256").update(text).digest("hex");
    const existing = this.lookup(context, message);
    if (existing) {
      if (existing.digest !== digest) throw new RpcError(-32602, "Message ID already has different content");
      return { task: existing, created: false };
    }
    if (this.db.prepare("SELECT 1 FROM tasks WHERE context=? AND status='working'").get(context)) {
      throw new RpcError(-32009, "A task is active in this conversation");
    }
    const id = randomUUID();
    this.db.prepare("INSERT INTO tasks(id,context,message,digest,status) VALUES(?,?,?,?,?)")
      .run(id, context, message, digest, "working");
    return { task: this.get(id), created: true };
  }

  lookup(context, message) {
    return this.db.prepare("SELECT * FROM tasks WHERE context=? AND message=?").get(context, message);
  }

  get(id) {
    const task = this.db.prepare("SELECT * FROM tasks WHERE id=?").get(id);
    if (!task) throw new RpcError(-32001, "Task not found");
    return task;
  }

  session(context) {
    return this.db.prepare("SELECT acp_id FROM sessions WHERE context=?").get(context)?.acp_id;
  }

  saveSession(context, sessionId) {
    this.db.prepare("INSERT INTO sessions VALUES(?,?)").run(context, sessionId);
  }

  append(id, event) {
    this.db.prepare(`INSERT INTO events SELECT ?, COALESCE(MAX(seq),0)+1, ?
      FROM events WHERE task=?`).run(id, JSON.stringify(event), id);
  }

  finish(id, status, text = "") {
    if (!TERMINAL.has(status)) throw new Error("Invalid terminal state");
    this.db.exec("BEGIN IMMEDIATE");
    try {
      const { changes } = this.db.prepare("UPDATE tasks SET status=?,closed_at=? WHERE id=? AND status='working'")
        .run(status, Date.now(), id);
      if (changes) this.append(id, { kind: "terminal", status, ...(text ? { text } : {}) });
      this.db.exec("COMMIT");
    } catch (error) {
      this.db.exec("ROLLBACK");
      throw error;
    }
  }

  prune(before) {
    // Durable submission IDs and the final sequence survive detail retention.
    this.db.prepare(`DELETE FROM events WHERE task IN (SELECT id FROM tasks WHERE closed_at < ?)
      AND seq < (SELECT MAX(last.seq) FROM events AS last WHERE last.task=events.task)`).run(before);
  }

  read(id, after, limit) {
    const task = this.get(id);
    const rows = this.db.prepare("SELECT seq,payload FROM events WHERE task=? AND seq>? ORDER BY seq LIMIT ?")
      .iterate(id, after, limit);
    const events = [];
    let bytes = 0;
    for (const { seq, payload } of rows) {
      if (!events.length && seq > after + 1) {
        throw new RpcError(-32010, "Earlier task events have expired", { firstAvailableSeq: seq, status: task.status });
      }
      bytes += Buffer.byteLength(payload) + 32;
      if (events.length && bytes > 512 * 1024) break;
      events.push({ seq, ...JSON.parse(payload) });
    }
    const nextSeq = events.at(-1)?.seq ?? after;
    const high = this.db.prepare("SELECT COALESCE(MAX(seq),0) AS seq FROM events WHERE task=?").get(id).seq;
    if (after > high) throw new RpcError(-32602, "Event cursor exceeds the stored sequence");
    return { events, nextSeq, terminal: TERMINAL.has(task.status) && nextSeq === high };
  }
}
