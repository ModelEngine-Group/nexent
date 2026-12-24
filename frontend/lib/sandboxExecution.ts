// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

const statuses = [
  "success",
  "failed",
  "cancelled",
  "timeout",
  "unknown",
  "denied",
  "unavailable",
];
const native = ["head", "tail", "grep", "wc", "cat"];
const controlled = [
  "ls",
  "mkdir",
  "touch",
  "cp",
  "mv",
  "rm",
  "rmdir",
  "write_file",
];

export interface SandboxExecution {
  phase: "not_dispatched" | "unconfirmed" | "exited";
  status: string;
  level?: "docker" | "kubernetes";
  scope?: "system" | "session";
  instance?: string;
  method?: "native" | "controlled";
  command?: string;
  elapsed_ms?: number;
  exit_code?: number | null;
  mutation?: "committed" | "unchanged" | "partial" | "unknown";
}

function validReceipt(value: SandboxExecution): boolean {
  if (!value || !statuses.includes(value.status)) return false;
  if (value.phase === "not_dispatched") {
    return Object.keys(value).length === 2 && value.status !== "success";
  }
  const allowed = [
    "phase",
    "status",
    "level",
    "scope",
    "instance",
    "method",
    "command",
    "elapsed_ms",
    "exit_code",
    "mutation",
  ];
  if (Object.keys(value).some((key) => !allowed.includes(key))) return false;
  if (value.phase !== "exited" && value.phase !== "unconfirmed") return false;
  if (value.level !== "docker" && value.level !== "kubernetes") return false;
  if (value.scope !== "session" && value.scope !== "system") return false;
  if (value.level === "kubernetes" && value.scope !== "system") return false;
  if (value.phase === "unconfirmed" && value.status !== "unknown") return false;
  if (
    typeof value.instance !== "string" ||
    !/^[0-9a-f]{12}$/.test(value.instance)
  )
    return false;
  if (!Number.isSafeInteger(value.elapsed_ms) || (value.elapsed_ms ?? -1) < 0)
    return false;
  const code = value.exit_code;
  if (code != null && (!Number.isInteger(code) || code < 0 || code > 255))
    return false;
  if (value.phase === "exited" && code == null) return false;
  if (
    value.mutation !== undefined &&
    !["committed", "unchanged", "partial", "unknown"].includes(value.mutation)
  )
    return false;
  if (value.status !== "success")
    return value.command === undefined && value.method === undefined;
  if (value.phase !== "exited" || !value.command) return false;
  if (code !== 0 && !(value.command === "grep" && code === 1)) return false;
  return value.method === "native"
    ? native.includes(value.command)
    : value.method === "controlled" && controlled.includes(value.command);
}

interface Call {
  type: string;
  toolName?: string;
  tool_call_id?: string;
  invocation_id?: string;
  sandboxExecution?: unknown;
}

// Both stream consumers and history use the same exact call key. Legacy calls have no receipt.
export function attachSandboxExecution(
  parts: Call[],
  chunk: { content: string; tool_call_id?: string; invocation_id?: string }
): boolean {
  if (
    !chunk.tool_call_id ||
    typeof chunk.content !== "string" ||
    chunk.content.length > 1024
  )
    return false;
  const matches = parts.filter(
    (part) =>
      part.type === "tool-call" &&
      part.toolName === "run_sandbox_command" &&
      part.tool_call_id === chunk.tool_call_id &&
      (part.invocation_id ?? "") === (chunk.invocation_id ?? "")
  );
  if (matches.length !== 1 || matches[0].sandboxExecution) return false;
  try {
    const data: SandboxExecution = JSON.parse(chunk.content);
    if (!validReceipt(data)) return false;
    // Keep prior stream snapshots stable and refresh memoized tool cards.
    parts[parts.indexOf(matches[0])] = {
      ...matches[0],
      sandboxExecution: data,
    };
    return true;
  } catch {
    return false;
  }
}
