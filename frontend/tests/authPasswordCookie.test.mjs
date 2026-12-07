// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { EventEmitter } from "node:events";
import fs from "node:fs";
import { PassThrough } from "node:stream";
import test from "node:test";
import vm from "node:vm";
import cookie from "cookie";

const source = fs.readFileSync(new URL("../server.js", import.meta.url), "utf8");

function slice(startMarker, endMarker) {
  const start = source.indexOf(startMarker);
  const end = source.indexOf(endMarker, start);
  assert.ok(start >= 0 && end > start, `missing slice ${startMarker}`);
  return source.slice(start, end);
}

// Load the production cookie helpers and auth interception without Next.js.
function buildContext(transport) {
  const context = vm.createContext({
    cookie,
    randomBytes,
    Buffer,
    URL,
    console,
    BASE_PATH: "",
    process: { env: {} },
    http: transport,
    https: transport,
  });
  vm.runInContext(slice("const COOKIE_NAMES =", "function getPreferredLocale"), context);
  vm.runInContext(slice("function parseCookies", "const SUPER_ADMIN_ROLES"), context);
  vm.runInContext(
    slice("const AUTH_INTERCEPT_ENDPOINTS", "function forwardAuthRequest") +
      ";globalThis.interceptEndpoints = AUTH_INTERCEPT_ENDPOINTS;",
    context
  );
  const forwardStart = source.indexOf("function forwardAuthRequest(");
  const forwardEnd = source.indexOf("\n}\n", forwardStart) + 2;
  vm.runInContext(source.slice(forwardStart, forwardEnd), context);
  return context;
}

test("the password endpoint is intercepted so session cookies can be replaced", () => {
  const context = buildContext({});
  assert.ok(context.interceptEndpoints.has("/api/user/password"));
});

test("password request body passes through the auth body preparation untouched", () => {
  const context = buildContext({});
  const body = Buffer.from(
    JSON.stringify({ old_password: "OldPass123", new_password: "NewPass456" })
  );
  assert.equal(
    context.prepareAuthRequestBody("/api/user/password", body, {}, {}),
    body
  );
});

function forwardPasswordChange({ statusCode = 200, payload }) {
  const scope = "c".repeat(32);
  const requestBody = Buffer.from(
    JSON.stringify({ old_password: "OldPass123", new_password: "NewPass456" })
  );
  const upstream = Object.assign(new EventEmitter(), {
    statusCode,
    headers: { "content-type": "application/json" },
  });
  let forwarded;
  const transport = {
    request(options, receive) {
      forwarded = options;
      return Object.assign(new EventEmitter(), {
        write(body) {
          forwarded.body = body;
        },
        end() {
          receive(upstream);
          upstream.emit("data", payload);
          upstream.emit("end");
        },
      });
    },
  };
  const context = buildContext(transport);

  const req = new PassThrough();
  req.headers = {
    cookie:
      `nexent_session_scope=${scope}; ` +
      `nexent_access_token_${scope}=old-access; ` +
      `nexent_refresh_token_${scope}=old-refresh`,
  };
  req.method = "PUT";
  req.url = "/api/user/password";
  req.parsedPathname = "/api/user/password";

  let setCookies = [];
  let status;
  let finalHeaders;
  let finalBody;
  const res = {
    getHeader: (name) => (name === "Set-Cookie" ? setCookies : undefined),
    setHeader: (name, values) => {
      assert.equal(name, "Set-Cookie");
      setCookies = values;
    },
    writeHead: (code, headers) => {
      status = code;
      finalHeaders = headers;
    },
    end: (body) => {
      finalBody = body;
    },
  };
  const done = new Promise((resolve) => {
    const originalEnd = res.end;
    res.end = (body) => {
      originalEnd(body);
      resolve();
    };
  });
  context.forwardAuthRequest(req, res, "http://management:5010");
  req.end(requestBody);
  return done.then(() => ({
    scope,
    requestBody,
    forwarded,
    setCookies,
    status,
    finalHeaders,
    finalBody,
  }));
}

test("password change injects the replacement session into the existing scope", async () => {
  const now = Math.floor(Date.now() / 1000);
  const session = {
    access_token: "new-access",
    refresh_token: "new-refresh",
    expires_at: now + 3600,
    expires_in_seconds: 3600,
    refresh_expires_at: now + 7200,
  };
  const result = await forwardPasswordChange({
    payload: Buffer.from(
      JSON.stringify({ message: "Password updated successfully", data: { session } })
    ),
  });

  // The browser credential is forwarded and the PUT body is not rewritten.
  assert.equal(result.forwarded.headers.authorization, "Bearer old-access");
  assert.deepEqual(result.forwarded.body, result.requestBody);
  assert.equal(result.forwarded.method, "PUT");

  assert.equal(result.status, 200);
  const jar = result.setCookies.map((entry) => cookie.parse(entry));
  const names = result.setCookies.map((entry) => entry.split("=")[0]);
  assert.ok(names.includes(`nexent_access_token_${result.scope}`));
  assert.ok(names.includes(`nexent_refresh_token_${result.scope}`));
  assert.ok(names.includes(`nexent_token_expires_at_${result.scope}`));
  assert.equal(jar[0][`nexent_access_token_${result.scope}`], "new-access");
  // The browser keeps its scope: no new scope cookie, no expiry of the old
  // credentials and no signed-out marker on a successful password change.
  assert.ok(!names.includes("nexent_session_scope"));
  assert.ok(!names.some((name) => name.startsWith("nexent_signed_out")));
  assert.ok(result.setCookies.every((entry) => !entry.includes("Max-Age=0")));
  assert.ok(
    result.setCookies
      .filter((entry) => !entry.startsWith("nexent_token_expires_at"))
      .every((entry) => entry.includes("HttpOnly"))
  );

  // Tokens never reach browser JavaScript; only the expiry metadata does.
  const sanitized = JSON.parse(result.finalBody.toString());
  assert.equal(sanitized.message, "Password updated successfully");
  assert.deepEqual(sanitized.data.session, {
    expires_at: session.expires_at,
    expires_in_seconds: session.expires_in_seconds,
  });
  assert.equal(
    result.finalHeaders["content-length"],
    String(result.finalBody.length)
  );
});

test("a rejected password change never replaces the session cookies", async () => {
  const payload = Buffer.from(JSON.stringify({ detail: "Invalid old password" }));
  const result = await forwardPasswordChange({ statusCode: 401, payload });

  assert.equal(result.status, 401);
  assert.deepEqual(result.setCookies, []);
  assert.deepEqual(result.finalBody, payload);
});