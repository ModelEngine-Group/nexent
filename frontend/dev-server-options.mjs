// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import fs from "node:fs";

const agentCardPath =
  /^\/(?:api\/)?nb\/a2a\/[^/?]+\/\.well-known\/agent-card\.json(?:\?|$)/;

export function prepareNorthboundProxyRequest(req, basePath) {
  req.url = req.url.slice(basePath.length);
  delete req.headers["x-nexent-web-base"];
  if (req.method === "GET" && agentCardPath.test(req.url)) {
    const scheme = req.socket.encrypted ? "https" : "http";
    req.headers["x-nexent-web-base"] = `${scheme}://${req.headers.host}${basePath}`;
    req.url = "/_web" + req.url;
  }
}

export function getDevBundlerOptions(dev, nodeModulesPath) {
  if (!dev) return {};

  // Turbopack cannot follow a worktree's shared dependency link outside its root.
  const sharedDependencies =
    fs.existsSync(nodeModulesPath) &&
    fs.lstatSync(nodeModulesPath).isSymbolicLink();

  return sharedDependencies ? { webpack: true } : { turbo: true };
}
