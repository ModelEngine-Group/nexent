// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fileURLToPath } from "node:url";
import { createServer } from "node:http";
import { createHash, randomBytes } from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import https from "node:https";
import { parse } from "node:url";
import httpProxy from "http-proxy";
import cookie from "cookie";
import path from "node:path";
import multiparty from "multiparty";
import dotenv from "dotenv";
import { BASE_PATH } from "./base-path.mjs";
import { buildPublicFrontendConfig } from "./base-path.mjs";
import { installServerFileLogging } from "./server-file-logging.mjs";
import {
  ensureDir,
  readLocaleConfig,
  saveLocaleConfig,
} from "./build-config.js";

const { createProxyServer } = httpProxy;
const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const dev = process.env.NODE_ENV !== "production";
let nextConfig;

installServerFileLogging(process.env.WEB_LOG_DIR);

if (!dev) {
  nextConfig = JSON.parse(
    fs.readFileSync(
      path.join(__dirname, ".next", "required-server-files.json"),
      "utf8"
    )
  ).config;
  process.env.__NEXT_PRIVATE_STANDALONE_CONFIG = JSON.stringify(nextConfig);
}

const { default: next } = await import("next");

// Load environment variables from deploy/env/.env
// In container environments, env vars are injected directly by Docker, so .env file may not exist
// Using optional: true to avoid errors if .env file is not found
dotenv.config({
  path: path.resolve(__dirname, "../deploy/env/.env"),
  override: false, // Don't override existing environment variables (important for Docker)
});

// Standalone production packaging does not include development-only helpers.
const devBundlerOptions = dev
  ? (await import("./dev-server-options.mjs")).getDevBundlerOptions(
      dev,
      path.join(__dirname, "node_modules")
    )
  : {};

const app = next({
  dev,
  ...devBundlerOptions,
  ...(nextConfig && { conf: nextConfig }),
});
const handle = app.getRequestHandler();

// Backend addresses
const HTTP_BACKEND = process.env.HTTP_BACKEND || "http://localhost:5010"; // config
const WS_BACKEND = process.env.WS_BACKEND || "ws://localhost:5014"; // runtime
const RUNTIME_HTTP_BACKEND =
  process.env.RUNTIME_HTTP_BACKEND || "http://localhost:5014"; // runtime
// Reuse the existing northbound service address, which conventionally ends with /api.
const NORTHBOUND_HTTP_BACKEND = (
  process.env.NORTHBOUND_API_SERVER || "http://localhost:5013"
).replace(/\/api$/, ""); // northbound
const MINIO_BACKEND = process.env.MINIO_ENDPOINT || "http://localhost:9010";

const BUILT_IN_PUBLIC_DIR = path.resolve(__dirname, "./public");
const PROJECT_CONFIG_DIR = path.resolve(
  process.env.PROJECT_CONFIG_DIR || BUILT_IN_PUBLIC_DIR
);
const ICON_UPLOAD_DIR = PROJECT_CONFIG_DIR;
const PORT = Number(process.env.PORT) || 3000;

const PROJECT_CONFIG_ASSETS = {
  "/modelengine-logo.png": {
    relativePath: "modelengine-logo.png",
    contentType: "image/png",
  },
  "/modelengine-logo2.png": {
    relativePath: "modelengine-logo2.png",
    contentType: "image/png",
  },
  "/browser-tab-logo.png": {
    relativePath: "browser-tab-logo.png",
    fallbackRelativePath: "modelengine-logo.png",
    contentType: "image/png",
  },
  "/browser-tab-logo.jpg": {
    relativePath: "browser-tab-logo.jpg",
    fallbackRelativePath: "modelengine-logo.png",
    contentType: "image/jpeg",
  },
  "/home-logo.png": {
    relativePath: "home-logo.png",
    fallbackRelativePath: "modelengine-logo.png",
    contentType: "image/png",
  },
  "/home-logo.jpg": {
    relativePath: "home-logo.jpg",
    fallbackRelativePath: "modelengine-logo.png",
    contentType: "image/jpeg",
  },
  "/locales/zh/custom.json": {
    relativePath: path.join("locales", "zh", "custom.json"),
    contentType: "application/json; charset=utf-8",
  },
  "/locales/en/custom.json": {
    relativePath: path.join("locales", "en", "custom.json"),
    contentType: "application/json; charset=utf-8",
  },
};

function withoutBasePath(pathname) {
  if (
    !BASE_PATH ||
    (pathname !== BASE_PATH && !pathname.startsWith(`${BASE_PATH}/`))
  ) {
    return pathname;
  }

  return pathname.slice(BASE_PATH.length) || "/";
}

function withBasePath(pathname) {
  return BASE_PATH ? `${BASE_PATH}${pathname}` : pathname;
}

function parseTimeout(value, fallback) {
  const parsed = Number.parseInt(value, 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : fallback;
}

const PROXY_TIMEOUT_MS = parseTimeout(
  process.env.PROXY_TIMEOUT_MS,
  10 * 60 * 1000
);
const PROXY_WS_TIMEOUT_MS = parseTimeout(
  process.env.PROXY_WS_TIMEOUT_MS,
  PROXY_TIMEOUT_MS
);
const SSE_PROXY_TIMEOUT_MS = parseTimeout(
  process.env.SSE_PROXY_TIMEOUT_MS,
  PROXY_TIMEOUT_MS
);

const proxy = createProxyServer({
  proxyTimeout: PROXY_TIMEOUT_MS,
  timeout: PROXY_TIMEOUT_MS,
});

// ============================================================================
// Cookie configuration
// ============================================================================
const COOKIE_NAMES = {
  ACCESS_TOKEN: "nexent_access_token",
  REFRESH_TOKEN: "nexent_refresh_token",
  EXPIRES_AT: "nexent_token_expires_at",
  SCOPE: "nexent_session_scope",
  SIGNED_OUT: "nexent_signed_out",
  OAUTH_PENDING: "nexent_oauth_pending",
};

const authCookieSecure = process.env.NEXENT_AUTH_COOKIE_SECURE !== "false";

function buildCookieOptions(httpOnly) {
  return {
    httpOnly,
    secure: authCookieSecure,
    sameSite: "lax",
    path: BASE_PATH || "/",
  };
}

function appendSetCookies(res, cookies) {
  const existing = res.getHeader("Set-Cookie") || [];
  const existingCookies = Array.isArray(existing) ? existing : [existing];
  res.setHeader("Set-Cookie", [...existingCookies, ...cookies].filter(Boolean));
}

const SESSION_SCOPE_MAX_AGE = 7 * 24 * 60 * 60;
const CAS_SCOPE_MAX_AGE = 400 * 24 * 60 * 60;

function sessionCookieScope(cookies) {
  const value = cookies[COOKIE_NAMES.SCOPE];
  return /^(?:cas-)?[a-f0-9]{32}$/.test(value ?? "") ? value : "";
}

function scopedCookieName(name, scope) {
  return scope ? `${name}_${scope}` : name;
}

function getSessionCookie(cookies, name) {
  const scope = sessionCookieScope(cookies);
  if (cookies[scopedCookieName(COOKIE_NAMES.SIGNED_OUT, scope)]) {
    return undefined;
  }
  return cookies[scopedCookieName(name, scope)];
}

// Use the already validated CAS response subject only to bind the browser write
// to the account that sent the request. Gateway still validates all credentials.
function sessionSubject(token) {
  try {
    return JSON.parse(Buffer.from(token.split(".")[1], "base64url")).sub;
  } catch {
    return undefined;
  }
}

function withoutLegacyAccessCookie(header, cookies) {
  if (!sessionCookieScope(cookies) && !cookies[COOKIE_NAMES.SIGNED_OUT]) {
    return header;
  }
  return (header ?? "")
    .split(";")
    .filter((entry) => !entry.trimStart().startsWith(`${COOKIE_NAMES.ACCESS_TOKEN}=`))
    .join(";");
}

function setAuthCookies(res, session, scope = "") {
  const cookies = [];

  const now = Math.floor(Date.now() / 1000);
  const expiresInSeconds = session.expires_at
    ? Math.max(0, session.expires_at - now)
    : session.expires_in_seconds || 3600;
  const refreshTokenMaxAge = session.refresh_expires_at
    ? Math.max(0, session.refresh_expires_at - now)
    : 0;

  if (session.access_token) {
    cookies.push(
      cookie.serialize(
        scopedCookieName(COOKIE_NAMES.ACCESS_TOKEN, scope),
        session.access_token,
        { ...buildCookieOptions(true), maxAge: expiresInSeconds }
      )
    );
  }

  const canRefresh = Boolean(session.refresh_token && refreshTokenMaxAge > 0);
  cookies.push(
    cookie.serialize(
      scopedCookieName(COOKIE_NAMES.REFRESH_TOKEN, scope),
      canRefresh ? session.refresh_token : "",
      { ...buildCookieOptions(true), maxAge: canRefresh ? refreshTokenMaxAge : 0 }
    )
  );

  if (session.expires_at) {
    cookies.push(
      cookie.serialize(
        scopedCookieName(COOKIE_NAMES.EXPIRES_AT, scope),
        String(session.expires_at),
        { ...buildCookieOptions(false), maxAge: expiresInSeconds }
      )
    );
  }

  if (cookies.length > 0) {
    appendSetCookies(res, cookies);
  }
}

function expireSessionCookies(res, scope) {
  const httpOnly = [COOKIE_NAMES.ACCESS_TOKEN, COOKIE_NAMES.REFRESH_TOKEN];
  const expired = [...httpOnly, COOKIE_NAMES.EXPIRES_AT].map((name) =>
    cookie.serialize(scopedCookieName(name, scope), "", {
      ...buildCookieOptions(httpOnly.includes(name)),
      maxAge: 0,
    })
  );
  appendSetCookies(res, expired);
}

function clearAuthCookies(res, scope = "") {
  expireSessionCookies(res, scope);
  // A delayed renewal for this scope can no longer restore a signed-out session.
  appendSetCookies(res, [cookie.serialize(scopedCookieName(COOKIE_NAMES.SIGNED_OUT, scope), "1", {
    ...buildCookieOptions(false),
    maxAge: SESSION_SCOPE_MAX_AGE,
  })]);
  clearPendingOAuthCookie(res);
}

function startBrowserSession(res, session, previousScope, isCas) {
  const scope = (isCas ? "cas-" : "") + randomBytes(16).toString("hex");
  expireSessionCookies(res, previousScope);
  if (previousScope) {
    appendSetCookies(res, [cookie.serialize(scopedCookieName(COOKIE_NAMES.SIGNED_OUT, previousScope), "", {
      ...buildCookieOptions(false),
      maxAge: 0,
    })]);
  }
  appendSetCookies(res, [cookie.serialize(COOKIE_NAMES.SCOPE, scope, {
    ...buildCookieOptions(false),
    maxAge: isCas ? CAS_SCOPE_MAX_AGE : SESSION_SCOPE_MAX_AGE,
  })]);
  setAuthCookies(res, session, scope);
}

function setPendingOAuthCookie(res, pendingToken) {
  appendSetCookies(res, [
    cookie.serialize(COOKIE_NAMES.OAUTH_PENDING, pendingToken, {
      ...buildCookieOptions(true),
      maxAge: 10 * 60,
    }),
  ]);
}

function clearPendingOAuthCookie(res) {
  appendSetCookies(res, [
    cookie.serialize(COOKIE_NAMES.OAUTH_PENDING, "", {
      ...buildCookieOptions(true),
      maxAge: 0,
    }),
  ]);
}

function getPreferredLocale(cookies) {
  const locale = cookies.NEXT_LOCALE;
  return locale === "en" || locale === "zh" ? locale : "zh";
}

function parseCookies(req) {
  return cookie.parse(req.headers.cookie || "");
}

const SUPER_ADMIN_ROLES = new Set(["SU", "SUPER_ADMIN"]);

async function isSuperAdminRequest(req) {
  const cookies = parseCookies(req);
  const token = getSessionCookie(cookies, COOKIE_NAMES.ACCESS_TOKEN);
  if (!token) {
    return false;
  }

  try {
    const response = await fetch(`${HTTP_BACKEND}/user/current_user_info`, {
      method: "GET",
      headers: { Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(5000),
    });

    if (!response.ok) {
      return false;
    }

    const data = await response.json();
    const userRole = data?.data?.user?.user_role;
    const roles = data?.data?.user?.roles ?? [userRole];
    return (
      Array.isArray(roles) &&
      roles.length === 1 &&
      SUPER_ADMIN_ROLES.has(roles[0])
    );
  } catch (error) {
    console.error(
      "[isSuperAdminRequest] Error checking super admin:",
      error.message
    );
    return false;
  }
}

function renameFile(oldPath, newFileName) {
  ensureDir(ICON_UPLOAD_DIR);
  fs.renameSync(oldPath, path.join(ICON_UPLOAD_DIR, newFileName));
}

function updateLocalConfig(oldData, newData) {
  if (!oldData || !newData) {
    return oldData;
  }
  const result = { ...oldData };
  for (const key of Object.keys(oldData)) {
    if (key === "homeLogo" || key === "tabLogo") continue;
    if (
      (key === "productName" || key === "homeTitle" || key === "tabTitle") &&
      typeof newData[key] === "string"
    ) {
      result[key] = newData[key].trim();
    } else if (newData[key]) {
      result[key] = newData[key];
    }
  }
  const homeTitle = newData.homeTitle ?? newData.tabTitle;
  if (typeof homeTitle === "string") result.homeTitle = homeTitle.trim();
  return result;
}

// ============================================================================
// Auth endpoint interception — manually forward and intercept tokens
// ============================================================================
const AUTH_INTERCEPT_ENDPOINTS = new Set([
  "/api/user/signin",
  "/api/user/signup",
  "/api/user/password",
  "/api/user/refresh_token",
  "/api/user/logout",
  "/api/user/revoke",
  "/api/user/oauth/callback",
  "/api/user/oauth/link",
  "/api/user/oauth/pending",
  "/api/user/oauth/complete",
  "/api/user/cas/config",
  "/api/user/cas/login",
  "/api/user/cas/callback",
  "/api/user/cas/renew",
  "/api/user/cas/renew_callback",
  "/api/user/cas/logout_callback",
]);

function collectRequestBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => resolve(Buffer.concat(chunks)));
    req.on("error", reject);
  });
}

/**
 * For the refresh_token endpoint, inject the refresh_token from cookie
 * into the request body so the backend can process it normally.
 * Sessions without a refresh cookie do not support automatic renewal.
 */
function prepareAuthRequestBody(pathname, body, cookies, res) {
  if (pathname === "/api/user/refresh_token") {
    const scope = sessionCookieScope(cookies);
    const refreshToken =
      !scope.startsWith("cas-")
        ? getSessionCookie(cookies, COOKIE_NAMES.REFRESH_TOKEN)
        : undefined;
    if (!refreshToken) {
      res.writeHead(204);
      res.end();
      return null;
    }
    return Buffer.from(JSON.stringify({ refresh_token: refreshToken }));
  }
  return body;
}

function isSameOriginRefresh(req) {
  const site = req.headers["sec-fetch-site"];
  if (site && site !== "same-origin") return false;
  try {
    const origin = new URL(req.headers.origin);
    const local = ["localhost", "127.0.0.1", "[::1]"].includes(origin.hostname);
    return origin.host === req.headers.host &&
      (origin.protocol === "https:" || (origin.protocol === "http:" && (local || !authCookieSecure)));
  } catch {
    return false;
  }
}

function forwardAuthRequest(req, res, targetUrl) {
  const parsedTarget = new URL(targetUrl);
  const transport = parsedTarget.protocol === "https:" ? https : http;
  const cookies = parseCookies(req);
  const scope = sessionCookieScope(cookies);

  const isRefresh = req.parsedPathname === "/api/user/refresh_token";
  if (isRefresh) {
    res.setHeader("Cache-Control", "no-store");
    if (!isSameOriginRefresh(req)) {
      res.writeHead(403);
      res.end();
      return;
    }
  }

  if (Object.prototype.hasOwnProperty.call(cookies, "nexent_can_refresh")) {
    appendSetCookies(res, [
      cookie.serialize("nexent_can_refresh", "", {
        ...buildCookieOptions(false),
        maxAge: 0,
      }),
    ]);
  }

  collectRequestBody(req)
    .then((rawBody) => {
      const body = prepareAuthRequestBody(
        req.parsedPathname,
        rawBody,
        cookies,
        res
      );

      // If body is null, prepareAuthRequestBody already sent the error response
      if (body === null) {
        return;
      }

      const forwardHeaders = { ...req.headers, host: parsedTarget.host };
      if (forwardHeaders.cookie) {
        forwardHeaders.cookie = withoutLegacyAccessCookie(forwardHeaders.cookie, cookies);
      }
      const accessToken = getSessionCookie(cookies, COOKIE_NAMES.ACCESS_TOKEN);

      // Use only the browser's session credential for cookie-backed renewal.
      if (isRefresh) {
        delete forwardHeaders.authorization;
        forwardHeaders["content-type"] = "application/json";
      }
      if (
        accessToken &&
        !forwardHeaders["authorization"]
      ) {
        forwardHeaders["authorization"] =
          `Bearer ${accessToken}`;
      }

      if (
        cookies[COOKIE_NAMES.OAUTH_PENDING] &&
        (req.parsedPathname === "/api/user/oauth/pending" ||
          req.parsedPathname === "/api/user/oauth/complete")
      ) {
        forwardHeaders["x-oauth-pending-token"] =
          cookies[COOKIE_NAMES.OAUTH_PENDING];
      }

      // Update content-length if body was modified
      if (body.length !== rawBody.length) {
        forwardHeaders["content-length"] = String(body.length);
      }

      const options = {
        hostname: parsedTarget.hostname,
        port: parsedTarget.port,
        path: req.url,
        method: req.method,
        headers: forwardHeaders,
      };

      const proxyReq = transport.request(options, (proxyRes) => {
        const responseChunks = [];
        proxyRes.on("data", (chunk) => responseChunks.push(chunk));
        proxyRes.on("end", () => {
          const responseBody = Buffer.concat(responseChunks);
          let finalBody = responseBody;

          try {
            const contentType = proxyRes.headers["content-type"] || "";
            if (
              contentType.includes("application/json") &&
              responseBody.length > 0
            ) {
              const data = JSON.parse(responseBody.toString());

              const isLogout = req.parsedPathname === "/api/user/logout";
              const isRevoke = req.parsedPathname === "/api/user/revoke";
              const isPasswordChange =
                req.parsedPathname === "/api/user/password";

              if (isLogout || isRevoke) {
                clearAuthCookies(res, scope);
              } else if (
                req.parsedPathname === "/api/user/oauth/callback" &&
                data.data &&
                data.data.requires_account_completion &&
                data.data.pending_token
              ) {
                setPendingOAuthCookie(res, data.data.pending_token);
                const locale = getPreferredLocale(cookies);
                res.writeHead(302, {
                  Location: withBasePath(`/${locale}/oauth/complete`),
                });
                res.end();
                return;
              } else if (data.data && data.data.session) {
                const session = data.data.session;
                const isOAuthCallback =
                  req.parsedPathname === "/api/user/oauth/callback";
                const isCasCallback =
                  req.parsedPathname === "/api/user/cas/callback";
                const isCasRenewCallback =
                  req.parsedPathname === "/api/user/cas/renew_callback";
                if (isCasRenewCallback && scope) {
                  const subject = sessionSubject(accessToken);
                  if (
                    !scope.startsWith("cas-") ||
                    !subject ||
                    subject !== sessionSubject(session.access_token)
                  ) {
                    res.writeHead(409);
                    res.end();
                    return;
                  }
                }
                if (isRefresh || isCasRenewCallback || isPasswordChange) {
                  // A renewal or password change may only write cookies for
                  // the scope present on its request; the browser keeps its
                  // session scope while the credentials are replaced.
                  setAuthCookies(res, session, scope);
                } else {
                  startBrowserSession(res, session, scope, isCasCallback);
                }
                if (isOAuthCallback) {
                  res.writeHead(302, { Location: withBasePath("/") });
                  res.end();
                  return;
                }
                if (isCasCallback) {
                  res.writeHead(302, {
                    Location: data.data.redirect_url || withBasePath("/"),
                  });
                  res.end();
                  return;
                }
                if (isCasRenewCallback) {
                  const html = Buffer.from(`<!doctype html><html><body><script>
window.parent && window.parent.postMessage({ type: "cas-renew-success" }, window.location.origin);
</script></body></html>`);
                  const responseHeaders = {
                    "content-type": "text/html; charset=utf-8",
                    "content-length": String(html.length),
                  };
                  const existingSetCookie = res.getHeader("Set-Cookie") || [];
                  const cookiesToSend = Array.isArray(existingSetCookie)
                    ? existingSetCookie
                    : [existingSetCookie];
                  if (cookiesToSend.filter(Boolean).length > 0) {
                    responseHeaders["set-cookie"] =
                      cookiesToSend.filter(Boolean);
                  }
                  res.writeHead(200, responseHeaders);
                  res.end(html);
                  return;
                }

                if (req.parsedPathname === "/api/user/oauth/complete") {
                  clearPendingOAuthCookie(res);
                }

                const sanitized = { ...data };
                sanitized.data = { ...data.data };
                sanitized.data.session = {
                  expires_at: session.expires_at,
                  expires_in_seconds: session.expires_in_seconds,
                };
                finalBody = Buffer.from(JSON.stringify(sanitized));
              } else if (
                req.parsedPathname === "/api/user/oauth/callback" &&
                data.data &&
                data.data.oauth_error
              ) {
                const errorParams = new URLSearchParams({
                  oauth_error: data.data.oauth_error,
                  oauth_error_description:
                    data.data.oauth_error_description || "",
                });
                res.writeHead(302, {
                  Location: `${withBasePath("/")}?${errorParams.toString()}`,
                });
                res.end();
                return;
              }
            }
          } catch {
            // If JSON parsing fails, pass through unchanged
          }

          // Copy response headers, but override content-length and set cookies
          const responseHeaders = { ...proxyRes.headers };
          delete responseHeaders["transfer-encoding"];
          responseHeaders["content-length"] = String(finalBody.length);
          // Merge Set-Cookie: proxyRes cookies + our auth cookies
          const existingSetCookie = res.getHeader("Set-Cookie") || [];
          const upstreamSetCookie = proxyRes.headers["set-cookie"] || [];
          const mergedCookies = [
            ...(Array.isArray(existingSetCookie)
              ? existingSetCookie
              : [existingSetCookie]),
            ...(Array.isArray(upstreamSetCookie)
              ? upstreamSetCookie
              : [upstreamSetCookie]),
          ].filter(Boolean);

          delete responseHeaders["set-cookie"];
          if (mergedCookies.length > 0) {
            responseHeaders["set-cookie"] = mergedCookies;
          }

          res.writeHead(proxyRes.statusCode, responseHeaders);
          res.end(finalBody);
        });
      });

      proxyReq.on("error", (err) => {
        console.error("[Auth Proxy] Forward error:", err.message);
        if (!res.headersSent) {
          res.writeHead(502, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ detail: "Backend unavailable" }));
        }
      });

      proxyReq.write(body);
      proxyReq.end();
    })
    .catch((err) => {
      console.error("[Auth Proxy] Body read error:", err.message);
      if (!res.headersSent) {
        res.writeHead(500, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ detail: "Internal proxy error" }));
      }
    });
}

// ============================================================================
// Cookie-to-Header injection for regular proxy requests
// ============================================================================
proxy.on("proxyReq", (proxyReq, req) => {
  const cookies = parseCookies(req);
  if (req.headers.cookie) {
    proxyReq.setHeader("Cookie", withoutLegacyAccessCookie(req.headers.cookie, cookies));
  }
  const accessToken = getSessionCookie(cookies, COOKIE_NAMES.ACCESS_TOKEN);
  if (accessToken && !proxyReq.getHeader("authorization")) {
    proxyReq.setHeader(
      "Authorization",
      `Bearer ${accessToken}`
    );
  }
});

proxy.on("error", (err, req, res) => {
  console.error("[Proxy] Forward error:", err.message);
  if (!res || res.headersSent || res.destroyed) return;
  res.writeHead(502, { "Content-Type": "application/json" });
  res.end(JSON.stringify({ detail: "Backend unavailable" }));
});

// ============================================================================
// Server setup
// ============================================================================
app.prepare().then(() => {
  const server = createServer(async (req, res) => {
    const parsedUrl = parse(req.url, true);
    const { pathname } = parsedUrl;
    const internalPathname = withoutBasePath(pathname);
    req.parsedPathname = internalPathname;

    const isProxyRequest =
      internalPathname.startsWith("/api/") ||
      internalPathname.startsWith("/nb/") ||
      (internalPathname.includes("/attachments/") &&
        !internalPathname.startsWith("/api/"));
    if (isProxyRequest && BASE_PATH) {
      req.url = req.url.slice(BASE_PATH.length) || "/";
    }

    // Route dispatch uses paths without the Next.js base path.
    if (handleFrontendConfigApi(internalPathname, req, res)) return;
    if (handleProjectConfigAsset(internalPathname, req, res)) return;
    if (await handleProjectConfigApi(internalPathname, req, res)) return;
    if (handleAttachmentProxy(internalPathname, req, res)) return;
    if (handleNorthboundProxy(internalPathname, req, res)) return;
    if (handleAllApiProxy(internalPathname, req, res)) return;

    // Fallback: let Next.js render pages and framework resources with basePath intact.
    handle(req, res, parsedUrl);
  });
  // Proxy WebSocket upgrade requests
  server.on("upgrade", (req, socket, head) => {
    const { pathname } = parse(req.url);
    const internalPathname = withoutBasePath(pathname);
    if (internalPathname.startsWith("/api/voice/")) {
      const cookies = parseCookies(req);
      const accessToken = getSessionCookie(cookies, COOKIE_NAMES.ACCESS_TOKEN);
      if (req.headers.cookie) {
        req.headers.cookie = withoutLegacyAccessCookie(req.headers.cookie, cookies);
      }
      if (accessToken && !req.headers.authorization) {
        req.headers.authorization = `Bearer ${accessToken}`;
      }
      if (BASE_PATH) {
        req.url = req.url.slice(BASE_PATH.length) || "/";
      }
      proxy.ws(
        req,
        socket,
        head,
        {
          target: WS_BACKEND,
          changeOrigin: true,
          proxyTimeout: PROXY_WS_TIMEOUT_MS,
          timeout: PROXY_WS_TIMEOUT_MS,
        },
        (err) => {
          console.error("[Proxy] WebSocket Proxy Error:", err);
          socket.destroy();
        }
      );
    }
  });

  server.listen(PORT, (err) => {
    if (err) throw err;
    console.log(`> Ready on http://localhost:${PORT}`);
    console.log("> --- Backend URL Configuration ---");
    console.log(`> HTTP Backend Target: ${HTTP_BACKEND}`);
    console.log(`> WebSocket Backend Target: ${WS_BACKEND}`);
    console.log(`> MinIO Backend Target: ${MINIO_BACKEND}`);
    console.log("> ---------------------------------");
  });
});

// ====================== 拆分独立路由处理函数 ======================
/**
 * 接口：/api/frontend-config
 */
function handleFrontendConfigApi(pathname, req, res) {
  if (pathname !== "/api/frontend-config") return false;

  res.setHeader("Content-Type", "application/json");
  res.end(JSON.stringify(buildPublicFrontendConfig(process.env)));
  return true;
}

function handleProjectConfigAsset(pathname, req, res) {
  const asset = PROJECT_CONFIG_ASSETS[pathname];
  if (!asset || (req.method !== "GET" && req.method !== "HEAD")) return false;

  const persistedPath = path.join(PROJECT_CONFIG_DIR, asset.relativePath);
  const builtInPath = path.join(BUILT_IN_PUBLIC_DIR, asset.relativePath);
  const fallbackPath = asset.fallbackRelativePath
    ? path.join(PROJECT_CONFIG_DIR, asset.fallbackRelativePath)
    : builtInPath;
  const selectedPath = fs.existsSync(persistedPath)
    ? persistedPath
    : fs.existsSync(fallbackPath)
      ? fallbackPath
      : asset.fallbackRelativePath
        ? path.join(BUILT_IN_PUBLIC_DIR, asset.fallbackRelativePath)
        : builtInPath;
  if (!fs.existsSync(selectedPath)) return false;

  res.writeHead(200, {
    "Content-Type":
      asset.fallbackRelativePath && selectedPath !== persistedPath
        ? "image/png"
        : asset.contentType,
    "Cache-Control": "no-store",
  });
  if (req.method === "HEAD") {
    res.end();
  } else {
    fs.createReadStream(selectedPath).pipe(res);
  }
  return true;
}

/**
 * 接口：/api/config/project-config 上传Logo+修改多语言配置
 */
async function handleProjectConfigApi(pathname, req, res) {
  if (pathname !== "/api/config/project-config") return false;

  // 权限校验
  if (!(await isSuperAdminRequest(req))) {
    sendJsonResponse(res, 403, { message: "Super admin access required" });
    return true;
  }

  // 文件上传处理
  ensureDir(ICON_UPLOAD_DIR);
  const form = new multiparty.Form({ uploadDir: ICON_UPLOAD_DIR });
  let uploadedFiles = {};
  try {
    const { fields, files } = await parseMultipartForm(form, req);
    uploadedFiles = files;
    updateAndSaveLocaleConfig(fields, files);
    sendJsonResponse(res, 200, { message: "success update" });
  } catch (err) {
    console.error(err);
    const status = err.httpCode || 400;
    res.writeHead(status, { "Content-Type": "text/plain" });
    res.end("Request failed");
  } finally {
    // Remove only multipart temporary files that were not moved into place.
    for (const file of Object.values(uploadedFiles).flat()) {
      if (file.path && fs.existsSync(file.path)) fs.unlinkSync(file.path);
    }
  }

  return true;
}

/**
 * 静态附件代理 /attachments/
 */
function handleAttachmentProxy(pathname, req, res) {
  const isAttachmentRoute =
    pathname.includes("/attachments/") && !pathname.startsWith("/api/");
  if (!isAttachmentRoute) return false;

  proxy.web(req, res, { target: MINIO_BACKEND });
  return true;
}

/**
 * Keep northbound calls on the same public origin as the web application.
 */
function handleNorthboundProxy(pathname, req, res) {
  if (!pathname.startsWith("/nb/")) return false;

  proxy.web(req, res, {
    target: NORTHBOUND_HTTP_BACKEND,
    changeOrigin: true,
    proxyTimeout: SSE_PROXY_TIMEOUT_MS,
    timeout: SSE_PROXY_TIMEOUT_MS,
  });
  return true;
}

/**
 * 统一处理所有 /api/ 代理转发逻辑
 */
function handleAllApiProxy(pathname, req, res) {
  if (!pathname.startsWith("/api/")) return false;



  // 1. 认证接口单独处理
  if (AUTH_INTERCEPT_ENDPOINTS.has(pathname)) {
    forwardAuthRequest(req, res, HTTP_BACKEND);
    return true;
  }

  // 2. 判断是否为 runtime 运行时接口
  const isConversationRun = /^\/api\/agent\/run\/?$/.test(pathname);
  const runtimePathPrefixes = [
    "/api/agent/nl2agent/run",
    "/api/agent/human-interactions",
    "/api/skills/nl2skill/run",
    "/api/conversation/",
    "/api/share/",
    "/api/file/preprocess",
  ];
  const isStorageUpload =
    req.method === "POST" && /^\/api\/file\/storage\/?$/.test(pathname);
  const isRuntime =
    isStorageUpload ||
    runtimePathPrefixes.some((prefix) => pathname.startsWith(prefix));

  // 3. skills 特殊接口
  // 分发代理目标
  if (isRuntime) {
    const runtimeProxyTimeout =
      pathname.startsWith("/api/agent/nl2agent/run") ||
      pathname.startsWith("/api/skills/nl2skill/run")
        ? SSE_PROXY_TIMEOUT_MS
        : PROXY_TIMEOUT_MS;
    proxy.web(req, res, getRuntimeProxyConfig(runtimeProxyTimeout));
  } else {
    const timeout = isConversationRun ? SSE_PROXY_TIMEOUT_MS : PROXY_TIMEOUT_MS;
    proxy.web(req, res, {
      target: HTTP_BACKEND,
      changeOrigin: true,
      proxyTimeout: timeout,
      timeout,
    });
  }

  return true;
}

// ====================== 通用工具函数（消除重复代码） ======================
/**
 * 通用返回JSON响应
 */
function sendJsonResponse(res, statusCode, data) {
  res.writeHead(statusCode, { "Content-Type": "application/json" });
  res.end(JSON.stringify(data));
}

/**
 * 解析 multipart/form-data 表单封装 Promise
 */
function parseMultipartForm(form, req) {
  return new Promise((resolve, reject) => {
    form.parse(req, (err, fields, files) => {
      if (err) reject(err);
      else resolve({ fields, files });
    });
  });
}

/**
 * Persist homepage branding and accept the previous upload field as an alias.
 */
function handleLogoUpload(files, fields = {}) {
  const homeFile = files.homeLogo?.[0] ?? files.tabLogo?.[0];
  let homeImage;
  let homeFilename;
  if (homeFile) {
    if (fs.statSync(homeFile.path).size > 200 * 1024) {
      throw Object.assign(new Error("Homepage logo exceeds 200KB"), {
        httpCode: 400,
      });
    }
    homeImage = fs.readFileSync(homeFile.path);
    const isPng = homeImage
      .subarray(0, 8)
      .equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]));
    const isJpeg = homeImage
      .subarray(0, 3)
      .equals(Buffer.from([255, 216, 255]));
    if (!isPng && !isJpeg) {
      throw Object.assign(new Error("Homepage logo must be PNG or JPEG"), {
        httpCode: 400,
      });
    }
    homeFilename = isPng ? "home-logo.png" : "home-logo.jpg";
  }
  if (files.logo) renameFile(files.logo[0].path, "modelengine-logo2.png");
  if (files.logo2) renameFile(files.logo2[0].path, "modelengine-logo.png");
  if (homeFile) {
    renameFile(homeFile.path, homeFilename);
    return `${homeFilename}?v=${createHash("sha256").update(homeImage).digest("hex").slice(0, 12)}`;
  }
  if (
    fields.removeHomeLogo?.[0] === "true" ||
    fields.removeTabLogo?.[0] === "true"
  ) {
    for (const name of ["home-logo.png", "home-logo.jpg"]) {
      const filename = path.join(ICON_UPLOAD_DIR, name);
      if (fs.existsSync(filename)) fs.unlinkSync(filename);
    }
    return "";
  }
  return undefined;
}

/**
 * Preserve legacy keys while storing localized homepage titles and a shared logo.
 */
function updateAndSaveLocaleConfig(fields, files = {}) {
  const configZh = readLocaleConfig("zh");
  const configEn = readLocaleConfig("en");

  const fieldsZh = JSON.parse(fields.configZh[0]);
  const fieldsEn = JSON.parse(fields.configEn[0]);
  if (
    !fieldsZh ||
    typeof fieldsZh !== "object" ||
    Array.isArray(fieldsZh) ||
    !fieldsEn ||
    typeof fieldsEn !== "object" ||
    Array.isArray(fieldsEn)
  ) {
    throw new Error("Locale configuration must be an object");
  }
  for (const [values, nameLimit, titleLimit] of [
    [fieldsZh, 20, 50],
    [fieldsEn, 50, 100],
  ]) {
    for (const [key, limit] of [
      ["productName", nameLimit],
      ["homeTitle", titleLimit],
      ["tabTitle", titleLimit],
    ]) {
      const value = values[key];
      if (
        value !== undefined &&
        (typeof value !== "string" || value.trim().length > limit)
      ) {
        throw Object.assign(new Error("Invalid branding title"), {
          httpCode: 400,
        });
      }
    }
  }
  const homeLogo = handleLogoUpload(files, fields);

  const newConfigZh = updateLocalConfig(configZh, fieldsZh);
  const newConfigEn = updateLocalConfig(configEn, fieldsEn);
  if (homeLogo !== undefined) {
    newConfigZh.homeLogo = homeLogo;
    newConfigEn.homeLogo = homeLogo;
  }

  saveLocaleConfig(JSON.stringify(newConfigZh, null, 2), "zh");
  saveLocaleConfig(JSON.stringify(newConfigEn, null, 2), "en");
}

/**
 * 获取 Runtime 代理公共配置
 */
function getRuntimeProxyConfig(timeout) {
  return {
    target: RUNTIME_HTTP_BACKEND,
    changeOrigin: true,
    proxyTimeout: timeout,
    timeout: timeout,
  };
}
