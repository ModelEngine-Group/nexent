// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

const agentCardPath =
  /^\/(?:api\/)?nb\/a2a\/[^/?]+\/\.well-known\/agent-card\.json(?:\?|$)/;
const branding =
  "(?:/(?:modelengine-logo2?\\.png|(?:browser-tab-logo|home-logo)\\.(?:jpg|png))|/locales/(?:zh|en)/custom\\.json)";

export function createViteProxy(basePath, gateway, minio) {
  const prefix = basePath.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const stripBase = (url) => url.slice(basePath.length) || "/";

  return {
    ["^" + prefix + branding + "(?:[?]|$)"]: {
      target: gateway,
      rewrite: (url) => "/api/web_branding/assets" + stripBase(url),
    },
    ["^" + prefix + "/(?:api/)?nb/"]: {
      target: gateway,
      // Vite provides the incoming socket before forwarding the request.
      bypass(req) {
        req.url = stripBase(req.url);
        delete req.headers["x-nexent-web-base"];
        if (req.method === "GET" && agentCardPath.test(req.url)) {
          const scheme = req.socket.encrypted ? "https" : "http";
          req.headers["x-nexent-web-base"] =
            `${scheme}://${req.headers.host}${basePath}`;
          req.url = "/_web" + req.url;
        }
      },
    },
    ["^" + prefix + "/api/"]: {
      target: gateway,
      ws: true,
      rewrite: (url) => "/_web" + stripBase(url),
    },
    ["^" + prefix + "/[^/]+/attachments/"]: {
      target: minio,
      rewrite: stripBase,
    },
  };
}
