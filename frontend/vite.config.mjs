// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import { BASE_PATH, buildPublicFrontendConfig } from "./base-path.mjs";
import { spaAliases } from "./spa/aliases.mjs";
import { preparePdfAssets } from "./scripts/prepare-pdf-assets.mjs";
import { createViteProxy } from "./scripts/vite-proxy.mjs";
import {
  collectPages,
  nginxMaps,
  pagePatterns,
  requestLocale,
} from "./scripts/static-pages.mjs";

const root = fileURLToPath(new URL(".", import.meta.url));
const pages = collectPages(root);
const patterns = pagePatterns(pages, BASE_PATH);
const localized = new RegExp(patterns.localized);
const unlocalized = new RegExp(patterns.unlocalized);
const notFound = new RegExp(patterns.not_found);
const gateway = process.env.HTTP_BACKEND || "http://localhost:5013";
const minio = process.env.MINIO_ENDPOINT || "http://localhost:9010";
const proxy = createViteProxy(BASE_PATH, gateway, minio);

async function requestMiddleware(req, res, next, renderNotFound, previewIndex) {
  const { pathname, search } = new URL(req.url || "/", "http://localhost");
  if (pathname === BASE_PATH + "/api/frontend-config") {
    res.setHeader("Content-Type", "application/json");
    res.setHeader("Cache-Control", "no-store");
    res.end(JSON.stringify(buildPublicFrontendConfig(process.env)));
    return;
  }
  if (req.method === "GET" || req.method === "HEAD") {
    if (
      previewIndex &&
      (pathname === BASE_PATH + "/index.html" || localized.test(pathname))
    ) {
      res.setHeader("Content-Type", "text/html; charset=utf-8");
      res.setHeader("Cache-Control", "no-cache");
      res.end(previewIndex);
      return;
    }
    if (localized.test(pathname)) {
      req.url = BASE_PATH + "/index.html" + search;
    } else if (unlocalized.test(pathname)) {
      const locale = requestLocale(
        req.headers.cookie,
        req.headers["accept-language"]
      );
      res.writeHead(307, {
        Location:
          BASE_PATH + "/" + locale + pathname.slice(BASE_PATH.length) + search,
      });
      res.end();
      return;
    } else if (notFound.test(pathname)) {
      try {
        const html = await renderNotFound();
        res.writeHead(404, {
          "Content-Type": "text/html; charset=utf-8",
          "Cache-Control": "no-cache",
        });
        res.end(req.method === "HEAD" ? undefined : html);
      } catch (error) {
        next(error);
      }
      return;
    }
  }
  next();
}

export default defineConfig(({ command }) => ({
  base: command === "build" ? "./" : BASE_PATH + "/",
  appType: "mpa",
  oxc: { jsx: { runtime: "automatic" } },
  define: Object.fromEntries(
    [
      "NEXT_PUBLIC_SHARE_BASE_URL",
      "NEXT_PUBLIC_KNOWLEDGE_BASE_MAX_FILE_SIZE_MB",
    ].map((name) => [
      "process.env." + name,
      JSON.stringify(process.env[name] ?? ""),
    ])
  ),
  resolve: {
    alias: [
      ...spaAliases,
      { find: "canvas", replacement: root + "lib/empty-canvas.js" },
      { find: "@/app", replacement: root + "app/[locale]" },
      { find: "@", replacement: root.replace(/\/$/, "") },
    ],
  },
  build: {
    rolldownOptions: {
      output: {
        // Serve module workers as JavaScript even on hosts without an mjs MIME mapping.
        // A new URL also avoids cached octet-stream responses for the PDF worker.
        assetFileNames: ({ names }) =>
          names.some((name) => name.endsWith(".mjs"))
            ? "assets/[name]-[hash].js"
            : "assets/[name]-[hash][extname]",
      },
      onwarn(warning, warn) {
        // Client-only bundles do not need the React Server Component directive.
        if (
          warning.code === "MODULE_LEVEL_DIRECTIVE" &&
          warning.message.includes("use client")
        )
          return;
        warn(warning);
      },
    },
  },
  plugins: [
    {
      name: "nexent-pages",
      buildStart() {
        preparePdfAssets();
      },
      resolveId(id) {
        if (id === "virtual:nexent-pages") return "\0" + id;
      },
      load(id) {
        if (id !== "\0virtual:nexent-pages") return;
        const entries = pages.map(
          ({ route, file }) =>
            JSON.stringify(route) +
            ": () => import(" +
            JSON.stringify(file) +
            ")"
        );
        return "export const pageLoaders = {" + entries.join(",\n") + "};";
      },
      generateBundle() {
        this.emitFile({
          type: "asset",
          fileName: ".nginx/pages.map",
          source: nginxMaps(pages),
        });
      },
      configureServer(server) {
        const index = readFileSync(resolve(root, "index.html"), "utf8");
        server.middlewares.use((req, res, next) =>
          requestMiddleware(req, res, next, () =>
            server.transformIndexHtml(BASE_PATH + "/index.html", index)
          )
        );
      },
      configurePreviewServer(server) {
        const index = readFileSync(
          resolve(root, server.config.build.outDir, "index.html"),
          "utf8"
        ).replace(
          '<base data-nexent-base href="./"',
          `<base data-nexent-base href="${BASE_PATH}/"`
        );
        server.middlewares.use((req, res, next) =>
          requestMiddleware(req, res, next, () => index, index)
        );
      },
    },
  ],
  server: { host: "0.0.0.0", port: 3000, strictPort: true, proxy },
  preview: { host: "0.0.0.0", port: 3000, strictPort: true, proxy },
}));
