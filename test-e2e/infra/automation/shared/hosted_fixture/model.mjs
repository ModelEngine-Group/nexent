// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

// The model runs offline on loopback. Only DSH can execute tools and read the seed file.
import { randomUUID } from "node:crypto";
import { createServer } from "node:http";
import { setTimeout as delay } from "node:timers/promises";

function blocks(message) {
  return Array.isArray(message.content) ? message.content : [{ type: "text", text: message.content }];
}

function modelReply(messages, tools) {
  const user = messages.filter(m => m.role === "user");
  const latest = user.at(-1);
  const result = blocks(latest).find(b => b.type === "tool_result");
  if (result) {
    const marker = JSON.stringify(result.content).match(/HOSTED_D4_V[12]/);
    return { type: "text", text: marker?.[0] ?? "Tool did not return a release marker." };
  }
  const text = blocks(latest).filter(b => b.type === "text").map(b => b.text).join("\n");
  if (text.includes("release.txt")) {
    const read = tools.find(t => /^(read|read_file|read_text_file)$/i.test(t.name));
    if (!read) return { type: "text", text: "Workspace read tool unavailable." };
    const key = Object.keys(read.input_schema?.properties ?? {}).find(k => /path/i.test(k));
    return { type: "tool_use", id: "tool_" + randomUUID(), name: read.name, input: { [key]: "/workspace/release.txt" } };
  }
  if (text.includes("口令") || text.includes("previous-marker")) {
    const history = user.slice(0, -1).flatMap(blocks).map(b => b.text ?? "").join("\n");
    const match = history.match(/(?:记住口令|remember-marker)\s+([\w-]+)/);
    return { type: "text", text: match?.[1] ?? "No saved passphrase" };
  }
  return { type: "text", text: "Controlled model response." };
}

const server = createServer(async (request, response) => {
  if (request.method !== "POST" || !request.url.startsWith("/v1/messages")) {
    response.writeHead(404).end();
    return;
  }
  try {
    const parts = [];
    for await (const part of request) parts.push(part);
    const input = JSON.parse(Buffer.concat(parts));
    const content = modelReply(input.messages, input.tools || []);
    if (JSON.stringify(input.messages.at(-1)).includes("wait-for-stop")) await delay(8000);
    if (response.destroyed) return;
    const message = { id: "msg_" + randomUUID(), type: "message", role: "assistant", model: input.model,
      content: [], stop_reason: null, stop_sequence: null, usage: { input_tokens: 10, output_tokens: 0 } };
    response.writeHead(200, { "Content-Type": "text/event-stream" });
    const event = (type, data) => response.write("event: " + type + "\ndata: " + JSON.stringify({ type, ...data }) + "\n\n");
    event("message_start", { message });
    const tool = content.type === "tool_use";
    event("content_block_start", { index: 0, content_block: tool ? { ...content, input: {} } : { type: "text", text: "" } });
    event("content_block_delta", { index: 0, delta: tool
      ? { type: "input_json_delta", partial_json: JSON.stringify(content.input) }
      : { type: "text_delta", text: content.text } });
    event("content_block_stop", { index: 0 });
    event("message_delta", { delta: { stop_reason: tool ? "tool_use" : "end_turn", stop_sequence: null }, usage: { output_tokens: 8 } });
    event("message_stop", {});
    response.end();
  } catch {
    response.writeHead(500).end();
  }
});
server.listen(19001, "127.0.0.1");
server.unref();
