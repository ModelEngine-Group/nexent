// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { cpSync, existsSync, mkdirSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { AcpClient } from "./acp.mjs";
import { hostedServer } from "./http.mjs";
import { Receipts } from "./receipts.mjs";
import { HostedAgent } from "./service.mjs";

const home = process.env.DSH_HOME || "/dsh-home";
const workspace = "/workspace";
mkdirSync(home, { recursive: true, mode: 0o700 });
mkdirSync(workspace, { recursive: true, mode: 0o700 });
if (existsSync("/opt/agent/seed") && readdirSync(workspace).length === 0) {
  cpSync("/opt/agent/seed", workspace, { recursive: true, force: false });
}
const { NEXENT_HOSTED_INSTANCE_TOKEN: token, ...childEnv } = process.env;
const receipts = new Receipts(join(home, "hosted-receipts.sqlite3"));
const prune = () => receipts.prune(Date.now() - 7 * 24 * 60 * 60 * 1000);
prune();
const retention = setInterval(prune, 60 * 60 * 1000);
retention.unref();
const acp = new AcpClient({ workspace, env: { ...childEnv, HOME: home, DSH_HOME: home },
  onUpdate: (session, update) => agent.update(session, update) });
const agent = new HostedAgent(receipts, acp, process.env.NEXENT_HOSTED_MODEL);
let initialized = false;
const server = hostedServer(agent, token, () => initialized && !acp.dead);
server.listen(8080, "0.0.0.0");
let shuttingDown = false;
async function shutdown(code) {
  if (shuttingDown) return;
  shuttingDown = true;
  initialized = false;
  clearInterval(retention);
  server.close();
  await agent.close();
  server.closeAllConnections();
  receipts.db.close();
  process.exitCode = code;
}
process.on("SIGTERM", () => shutdown(0));
process.on("SIGINT", () => shutdown(0));
acp.ready.then(() => { initialized = true; }, () => shutdown(1));
acp.process.once("close", () => shutdown(1));
