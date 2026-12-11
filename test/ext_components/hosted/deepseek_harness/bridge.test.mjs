// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { Receipts } from "../../../../deploy/hosted-agents/deepseek-harness/receipts.mjs";
import { HostedAgent } from "../../../../deploy/hosted-agents/deepseek-harness/service.mjs";
import { hostedServer } from "../../../../deploy/hosted-agents/deepseek-harness/http.mjs";
import { modelChoice } from "../../../../deploy/hosted-agents/deepseek-harness/acp.mjs";

test("resolve the granted model against actual provider-qualified ACP choices", () => {
  const official = JSON.stringify(["deepseek-official", "deepseek-flash"]);
  const other = JSON.stringify(["custom", "deepseek-flash"]);
  const option = { options: [
    { group: "custom", options: [{ name: "deepseek-flash", value: other }] },
    { group: "deepseek-official", options: [{ name: "DeepSeek Flash", value: official }] },
  ] };
  assert.equal(modelChoice(option, "deepseek-flash"), official);
  assert.equal(modelChoice(option, other), other);
  assert.throws(() => modelChoice(option, "absent"), /not advertised/);
});

test("task receipts survive restart and never repeat uncertain work", t => {
  const directory = mkdtempSync(join(tmpdir(), "nexent-hosted-"));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  const filename = join(directory, "receipts.db");
  const store = new Receipts(filename);
  const first = store.submit("ctx", "msg", "hello");
  store.saveSession("ctx", "acp-session");
  assert.equal(store.submit("ctx", "msg", "hello").created, false);
  assert.throws(() => store.submit("ctx", "msg", "changed"), /different content/);
  assert.throws(() => store.submit("ctx", "next", "question"), /active/);
  store.db.close();
  const recovered = new Receipts(filename);
  t.after(() => recovered.db.close());
  assert.equal(recovered.session("ctx"), "acp-session");
  assert.equal(recovered.submit("ctx", "msg", "hello").created, false);
  assert.equal(recovered.get(first.task.id).status, "failed");
  const page = recovered.read(first.task.id, 0, 10);
  assert.deepEqual(page.events.map(e => [e.seq, e.kind, e.status]), [[1, "terminal", "failed"]]);
  assert.equal(page.terminal, true);
});

test("A2A exposes ordered answers and confirms cancellation on the correct ACP session", async t => {
  const store = new Receipts(":memory:");
  const calls = new Map();
  let serial = 0;
  const fake = {
    async open(saved) { return saved || "s" + ++serial; },
    async prompt(session, text) { return new Promise(resolve => calls.set(text, { session, resolve })); },
    cancel(session) { for (const call of calls.values()) if (call.session === session) call.resolve({ stopReason: "cancelled" }); },
    async close() {},
  };
  const agent = new HostedAgent(store, fake);
  const token = "test-private-instance-token";
  const server = hostedServer(agent, token, () => true);
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  t.after(async () => {
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    store.db.close();
  });
  const url = "http://127.0.0.1:" + server.address().port + "/a2a";
  function rpc(method, params) {
    return fetch(url, { method: "POST", headers: { authorization: "Bearer " + token },
      body: JSON.stringify({ jsonrpc: "2.0", id: 7, method, params }) });
  }
  assert.equal((await fetch(url, { method: "POST" })).status, 401);
  async function submit(contextId, messageId, text) {
    const r = await rpc("SendStreamingMessage", { message: { contextId, messageId, role: "ROLE_USER", parts: [{ text }] } });
    const reader = r.body.getReader();
    const { value } = await reader.read();
    const task = JSON.parse(new TextDecoder().decode(value).split("\n")[0].slice(6)).result.task;
    await reader.cancel();
    return task;
  }
  const a = await submit("A", "1", "first");
  const b = await submit("B", "1", "second");
  assert.notEqual(a.id, b.id);
  const repeated = await submit("A", "1", "first");
  assert.equal(repeated.id, a.id);
  assert.equal(calls.size, 2);
  const second = calls.get("second");
  agent.update(second.session, { sessionUpdate: "agent_thought_chunk", content: { type: "text", text: "hidden" } });
  agent.update(second.session, { sessionUpdate: "tool_call", kind: "read", title: "/secret/file" });
  agent.update(second.session, { sessionUpdate: "agent_message_chunk", content: { type: "text", text: "answer" } });
  second.resolve({ stopReason: "end_turn" });
  await rpc("CancelTask", { id: a.id });
  const state = async id => (await (await rpc("GetTask", { id })).json()).result.status.state;
  assert.equal(await state(a.id), "TASK_STATE_CANCELED");
  assert.equal(await state(b.id), "TASK_STATE_COMPLETED");
  const args = { taskId: b.id, afterSeq: 0, limit: 2 };
  const page = (await (await rpc("nexent.hosted.readEvents", args)).json()).result;
  assert.deepEqual(page.events, [{ seq: 1, kind: "tool", name: "read", status: "pending" },
    { seq: 2, kind: "answer", text: "answer" }]);
  assert.equal(page.terminal, false);
  const tail = (await (await rpc("nexent.hosted.readEvents", { ...args, afterSeq: page.nextSeq })).json()).result;
  assert.deepEqual(tail.events, [{ seq: 3, kind: "terminal", status: "completed" }]);
  assert.equal(tail.terminal, true);
});

test("expired progress keeps the terminal receipt and rejects gaps", t => {
  const store = new Receipts(":memory:");
  t.after(() => store.db.close());
  const { task } = store.submit("context", "message", "original content");
  store.append(task.id, { kind: "answer", text: "answer" });
  store.finish(task.id, "completed");
  store.prune(Date.now() + 1);
  assert.throws(() => store.read(task.id, 0, 8),
    error => error.code === -32010 && error.data.firstAvailableSeq === 2 && error.data.status === "completed");
  assert.deepEqual(store.read(task.id, 1, 8).events, [{ seq: 2, kind: "terminal", status: "completed" }]);
  assert.deepEqual(store.read(task.id, 2, 8), { events: [], nextSeq: 2, terminal: true });
  assert.equal(store.submit("context", "message", "original content").created, false);
});
