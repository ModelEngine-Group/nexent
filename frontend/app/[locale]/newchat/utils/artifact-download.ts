// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { API_ENDPOINTS } from "@/services/api";

interface MessageFile {
  name?: string;
  object_name?: string;
}

/** Match a generated link only against the current answer's uploaded objects. */
export function resolveArtifactDownload(
  href: string | undefined,
  label: string | undefined,
  files: readonly MessageFile[] | undefined
): string | undefined {
  if (!files?.length || !href?.startsWith("s3://")) return undefined;
  const match = /^s3:\/\/[^/]+\/(workspace\/[^/]+\/[^/]+\/outputs\/.+)$/.exec(
    href
  );
  if (!match) return undefined;

  let parts: string[];
  try {
    parts = match[1].split("/").map(decodeURIComponent);
  } catch {
    return undefined;
  }
  if (
    parts.some(
      (part) => !part || part === "." || part === ".." || /[/\\]/.test(part)
    )
  ) {
    return undefined;
  }

  const key = parts.join("/");
  const directory = key.slice(0, key.lastIndexOf("/") + 1);
  const exact = files.find((file) => file.object_name === key);
  // A model can corrupt a percent-encoded filename while keeping the label
  // correct. Never guess from file order, extension or a different run.
  const candidates = files.filter(
    (file) =>
      label &&
      file.name === label &&
      file.object_name?.startsWith(directory) &&
      !file.object_name.slice(directory.length).includes("/")
  );
  const file = exact ?? (candidates.length === 1 ? candidates[0] : undefined);
  if (!file?.object_name) return undefined;
  const segments = file.object_name.split("/");
  if (
    segments.some(
      (part) => !part || part === "." || part === ".." || part.includes("\\")
    )
  ) {
    return undefined;
  }
  return API_ENDPOINTS.storage.file(
    segments.map(encodeURIComponent).join("/"),
    "stream",
    file.name
  );
}
