// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { timingSafeEqual } from "node:crypto";
import { once } from "node:events";
import { createServer } from "node:http";
import { RpcError } from "./receipts.mjs";

const card = {
  name: "DeepSeek Harness", description: "A persistent ACP workspace agent", version: "1",
  supportedInterfaces: [{ url: "/a2a", protocolBinding: "JSONRPC", protocolVersion: "1.0" }],
  defaultInputModes: ["text/plain"], defaultOutputModes: ["text/plain"],
  capabilities: { streaming: true, extensions: [{ uri: "urn:nexent:hosted:v1", required: true }] },
  skills: [{ id: "workspace", name: "Workspace assistant", description: "Answer questions using project files", tags: ["workspace"] }],
};
const states = { working: "TASK_STATE_WORKING", completed: "TASK_STATE_COMPLETED",
  stopped: "TASK_STATE_CANCELED", failed: "TASK_STATE_FAILED" };

function taskView(task) {
  return { id: task.id, contextId: task.context, status: { state: states[task.status] } };
}

function identifier(value) {
  if (typeof value !== "string" || !value.trim() || value.length > 256) throw new RpcError(-32602, "Invalid identifier");
  return value;
}

async function body(request) {
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > 512 * 1024) throw new RpcError(-32600, "Request exceeds the hosted input limit");
    chunks.push(chunk);
  }
  try {
    return JSON.parse(Buffer.concat(chunks).toString("utf8"));
  } catch {
    throw new RpcError(-32700, "Invalid JSON");
  }
}

function send(response, status, value) {
  response.writeHead(status, { "Content-Type": "application/json", "Cache-Control": "no-store" });
  response.end(JSON.stringify(value));
}

async function stream(agent, reply, rpcId, task) {
  reply.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-store", "X-Accel-Buffering": "no" });
  const controller = new AbortController();
  reply.on("close", () => controller.abort());
  const signal = controller.signal;
  async function frame(result) {
    const packet = { jsonrpc: "2.0", id: rpcId, result };
    if (!reply.write("data: " + JSON.stringify(packet) + "\n\n")) await once(reply, "drain", { signal });
  }
  try {
    await frame({ task: taskView(task) });
    let cursor = 0;
    while (!signal.aborted) {
      const batch = agent.read(task.id, cursor, 64);
      for (const event of batch.events) {
        const metadata = { "urn:nexent:hosted:v1": event };
        if (event.kind === "answer") {
          await frame({ artifactUpdate: { taskId: task.id, contextId: task.context,
            artifact: { artifactId: "answer", parts: [{ text: event.text }] }, append: true, metadata } });
        } else {
          await frame({ statusUpdate: { taskId: task.id, contextId: task.context, metadata,
            status: { state: event.kind === "terminal" ? states[event.status] : states.working } } });
        }
      }
      cursor = batch.nextSeq;
      if (batch.terminal) break;
      if (batch.events.length) continue;
      // The journal read and listener registration run in the same event-loop turn.
      await once(agent.changes, task.id, { signal });
    }
  } catch (error) {
    if (!signal.aborted) throw error;
  } finally {
    reply.end();
  }
}

export function hostedServer(agent, token, ready) {
  if (!token || token.trim().length < 16) throw new Error("A private instance token is required");
  const expected = Buffer.from("Bearer " + token);
  return createServer(async (req, res) => {
    let id = null;
    try {
      if (req.method === "GET" && req.url === "/health/ready") {
        const healthy = ready();
        return send(res, healthy ? 200 : 503, { ready: healthy });
      }
      if (req.method === "GET" && req.url === "/.well-known/agent-card.json") return send(res, 200, card);
      if (req.method !== "POST" || req.url !== "/a2a") return send(res, 404, { error: "Not found" });
      const supplied = Buffer.from(req.headers.authorization || "");
      if (supplied.length !== expected.length || !timingSafeEqual(supplied, expected)) {
        return send(res, 401, { error: "Unauthorized" });
      }
      const request = await body(req);
      if (request?.jsonrpc !== "2.0" || !["number","string"].includes(typeof request.id)) {
        throw new RpcError(-32600, "Invalid JSON-RPC request");
      }
      id = request.id;
      const p = request.params ?? {};
      let result;
      switch (request.method) {
        case "SendStreamingMessage": {
          const message = p.message;
          if (message?.role !== "ROLE_USER" || !Array.isArray(message.parts)
              || !message.parts.length || !message.parts.every(part => typeof part?.text === "string" && part.text.length)) {
            throw new RpcError(-32602, "Only user text is supported");
          }
          if (!ready()) throw new RpcError(-32003, "Harness is not ready");
          const task = agent.submit(identifier(message.contextId), identifier(message.messageId),
            message.parts.map(part => part.text).join("\n"));
          await stream(agent, res, id, task);
          return;
        }
        case "nexent.hosted.resolveSubmission":
          result = agent.resolve(identifier(p.contextId), identifier(p.messageId));
          break;
        case "nexent.hosted.readEvents":
          result = agent.read(identifier(p.taskId), p.afterSeq ?? 0, p.limit ?? 64);
          break;
        case "GetTask":
          result = taskView(agent.get(identifier(p.id)));
          break;
        case "CancelTask":
          result = taskView(agent.cancel(identifier(p.id)));
          break;
        default:
          throw new RpcError(-32601, "Method not found");
      }
      send(res, 200, { jsonrpc: "2.0", id, result });
    } catch (error) {
      if (res.headersSent || res.destroyed) return res.destroy();
      const rpc = error instanceof RpcError ? error : new RpcError(-32603, "Hosted operation failed");
      send(res, 200, { jsonrpc: "2.0", id, error: { code: rpc.code, message: rpc.message, data: rpc.data } });
    }
  });
}
