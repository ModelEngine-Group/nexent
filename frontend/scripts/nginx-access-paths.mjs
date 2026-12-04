// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

import { collectPages } from "./static-pages.mjs";

const converters = {
  str: "[^/]+",
  int: "[0-9]+",
  float: "[0-9]+(?:\\.[0-9]+)?",
  uuid: "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
  path: ".*",
};
function routeMapping(route) {
  const template = route.replace(/\/$/, "") || "/";
  if (template === "/")
    return { key: "/", path: "/", parameters: 0, greedy: false };
  if (!template.startsWith("/"))
    throw new Error("Invalid access log route: " + route);

  let parameters = 0;
  let greedy = false;
  const segments = template
    .slice(1)
    .split("/")
    .map((segment) => {
      const parameter =
        /^\{([a-zA-Z_][a-zA-Z0-9_]*)(?::(str|int|float|uuid|path))?\}$/.exec(
          segment
        );
      if (parameter) {
        const converter = parameter[2] || "str";
        parameters++;
        if (converter === "path") greedy = true;
        return converters[converter];
      }
      if (!/^[a-zA-Z0-9_.:-]+$/.test(segment))
        throw new Error("Invalid access log route: " + route);
      return segment.replace(/\./g, "\\.");
    });
  return {
    key: parameters ? "~^/" + segments.join("/") + "$" : template,
    path: template.replace(/:(str|int|float|uuid|path)\}/g, "}"),
    parameters,
    greedy,
  };
}

export function nginxAccessMap(pages, routes) {
  const pagePaths = pages.flatMap(({ route }) =>
    ["", "/zh", "/en"].map(
      (locale) => locale + "/" + route.replace(/:(\w+)/g, "{$1}")
    )
  );
  const templates = new Set([
    "/healthz",
    "/index.html",
    "/api",
    "/api/frontend-config",
    "/api/web_branding/assets",
    "/nexent/attachments",
    "/nexent/attachments/{object:path}",
    ...pagePaths,
    ...routes.map(({ path }) => path),
  ]);
  // Match literals and more specific templates before catch-all paths.
  const entries = [...templates]
    .map(routeMapping)
    .sort(
      (left, right) =>
        left.parameters - right.parameters ||
        Number(left.greedy) - Number(right.greedy) ||
        right.path.length - left.path.length
    );
  const mappings = new Map();
  for (const { key, path, parameters } of entries) {
    if (!mappings.has(key)) {
      mappings.set(
        key,
        parameters ? JSON.stringify(path) : "$nexent_log_original_path"
      );
    }
  }
  const lines = [...mappings].map(
    ([key, value]) => `    ${JSON.stringify(key)} ${value};`
  );
  return [
    "map $nexent_relative_request $nexent_log_original_path {",
    "    default -;",
    '    "~^(?<log_original_path>[^?]+)" $log_original_path;',
    "}",
    "map $nexent_site_path $nexent_log_key {",
    "    default $nexent_site_path;",
    "    '' $nexent_public_path;",
    '    "~^(.+)/$" $1;',
    "}",
    "map $nexent_log_key $nexent_log_path {",
    "    default $nexent_log_original_path;",
    ...lines,
    "    # Redact unexpected suffixes on share links as well.",
    '    "~^(?<log_share_path>/(?:zh/|en/)?share)/.+$" "$log_share_path/{shareId}";',
    '    "~^/api/share/.+$" "/api/share/{share_token}";',
    "}",
    "",
  ].join("\n");
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  const { routes } = JSON.parse(readFileSync(process.argv[2], "utf8"));
  process.stdout.write(nginxAccessMap(collectPages(process.cwd()), routes));
}
