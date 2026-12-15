// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { readdirSync } from "node:fs";
import path from "node:path";

export function collectPages(frontendRoot) {
  const directory = path.join(frontendRoot, "app", "[locale]");
  return readdirSync(directory, { recursive: true })
    .filter((name) => path.basename(name) === "page.tsx")
    .sort()
    .map((name) => {
      const file = name.split(path.sep).join("/");
      const route = file
        .replace(/(^|\/)page\.tsx$/, "")
        .replace(/\[([\w]+)\]/g, ":$1");
      return { route, file: "/app/[locale]/" + file };
    });
}

function escapeRegex(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function pagePatterns(pages, basePath) {
  const routes = pages
    .filter(({ route }) => route)
    .map(({ route }) =>
      route
        .split("/")
        .map((segment) =>
          segment.startsWith(":") ? "[^/.]+" : escapeRegex(segment)
        )
        .join("/")
    );
  const suffix = "(?:/(?:" + routes.join("|") + "))?/?$";
  const prefix = "^" + escapeRegex(basePath);
  return {
    localized: prefix + "/(?:zh|en)" + suffix,
    unlocalized: prefix + suffix,
    not_found:
      prefix +
      "/(?!(?:api|assets|locales|nb|node_modules|nexent/attachments)(?:/|$))(?:[^/.@][^/.]*/)*[^/.@][^/.]*/?$",
  };
}

export function nginxMaps(pages) {
  return Object.entries(pagePatterns(pages, ""))
    .map(
      ([name, pattern]) =>
        "map $uri $nexent_" +
        name +
        "_page {\n    default 0;\n    ~" +
        pattern +
        " 1;\n}\n"
    )
    .join("\n");
}

export function requestLocale(cookie, languages) {
  const saved = /(?:^|;\s*)NEXT_LOCALE=(zh|en)(?:;|$)/.exec(cookie || "");
  return saved?.[1] || (/^en/i.test(languages || "") ? "en" : "zh");
}
