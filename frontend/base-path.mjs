// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

const browserBasePath =
  typeof document === "undefined"
    ? undefined
    : document
        .querySelector("base[data-nexent-base]")
        ?.getAttribute("href")
        ?.replace(/\/$/, "");

function normalizeBasePath(value) {
  const trimmed = value.trim();

  if (trimmed === "" || trimmed === "/") {
    return "";
  }

  if (!/^(?:\/[a-zA-Z0-9_~-]+)+$/.test(trimmed)) {
    throw new Error(
      "basePath must be '/' or an absolute path with segments containing only letters, digits, underscores, hyphens, or tildes"
    );
  }

  return trimmed;
}

export const BASE_PATH = normalizeBasePath(
  browserBasePath ?? process.env.NEXT_PUBLIC_BASE_PATH ?? "/"
);

function trimTrailingSlashes(value) {
  return value.trim().replace(/\/+$/, "");
}

export function buildPublicFrontendConfig(environment) {
  const config = {
    shareBaseUrl:
      environment.SHARE_BASE_URL ||
      environment.NEXT_PUBLIC_SHARE_BASE_URL ||
      "",
  };
  const northboundBaseUrl = environment.NORTHBOUND_EXTERNAL_URL;
  if (northboundBaseUrl?.trim()) {
    config.northboundBaseUrl = trimTrailingSlashes(northboundBaseUrl);
  }
  return config;
}
