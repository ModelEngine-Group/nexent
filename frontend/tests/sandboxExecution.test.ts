// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import assert from "node:assert/strict";
import test from "node:test";

// @ts-expect-error -- Node's TypeScript runner needs the file extension.
import { attachSandboxExecution } from "../lib/sandboxExecution.ts";

const call = (id: string) => ({
  type: "tool-call",
  toolName: "run_sandbox_command",
  tool_call_id: id,
  invocation_id: "root",
  sandboxExecution: undefined as unknown,
});

const receipt = {
  phase: "exited",
  status: "success",
  level: "docker",
  scope: "system",
  instance: "abcdef123456",
  method: "native",
  command: "grep",
  elapsed_ms: 0,
  exit_code: 1,
};

test("live and replayed results attach only to the exact invocation", () => {
  const a = call("a");
  const b = call("b");
  const parts = [a, b];
  const chunk = {
    tool_call_id: "a",
    invocation_id: "root",
    content: JSON.stringify(receipt),
  };
  assert.equal(
    attachSandboxExecution(parts, { ...chunk, invocation_id: "child" }),
    false
  );
  assert.equal(
    attachSandboxExecution(parts, { ...chunk, tool_call_id: undefined }),
    false
  );
  assert.equal(attachSandboxExecution(parts, chunk), true);
  assert.equal(a.sandboxExecution, undefined);
  assert.deepEqual(parts[0].sandboxExecution, receipt);
  assert.equal(b.sandboxExecution, undefined);
  assert.equal(attachSandboxExecution(parts, chunk), false);
});

test("old or malformed records cannot invent a target or expose arbitrary fields", () => {
  for (const data of [
    {},
    { ...receipt, instance: "/mnt/work" },
    { ...receipt, command: "secret" },
    { ...receipt, content: "private" },
    { ...receipt, elapsed_ms: -1 },
    { ...receipt, exit_code: false },
  ]) {
    const item = call("x");
    assert.equal(
      attachSandboxExecution([item], {
        tool_call_id: "x",
        invocation_id: "root",
        content: JSON.stringify(data),
      }),
      false
    );
    assert.equal(item.sandboxExecution, undefined);
  }
  const rejected = { phase: "not_dispatched", status: "denied" };
  const parts = [call("x")];
  assert.equal(
    attachSandboxExecution(parts, {
      tool_call_id: "x",
      invocation_id: "root",
      content: JSON.stringify(rejected),
    }),
    true
  );
  assert.deepEqual(parts[0].sandboxExecution, rejected);
});

test("ambiguous or inconsistent metadata cannot update the visible call", () => {
  const chunk = {
    tool_call_id: "a",
    invocation_id: "root",
    content: JSON.stringify(receipt),
  };
  assert.equal(attachSandboxExecution([call("a"), call("a")], chunk), false);
  for (const data of [
    { ...receipt, level: "kubernetes", scope: "session" },
    { ...receipt, phase: "unconfirmed" },
    { ...receipt, exit_code: 125 },
  ]) {
    assert.equal(
      attachSandboxExecution([call("a")], {
        ...chunk,
        content: JSON.stringify(data),
      }),
      false
    );
  }
});
