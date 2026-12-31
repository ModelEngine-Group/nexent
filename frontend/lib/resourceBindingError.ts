// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/** The code the Management service answers when a tool or skill to bind is not granted to the caller. */
const RESOURCE_NOT_VISIBLE = "resource_not_visible";

/**
 * The localized reason when the server refused to bind a tool or skill because
 * the caller holds no grant for it; `null` for every other error.
 *
 * The code reaches the caller in two shapes: as the `code` of the shared
 * request helper's `ApiError`, and as `detail.code` of the error that the
 * repository import service throws.
 */
export function getResourceNotVisibleMessage(
  error: unknown,
  t: (key: string) => string
): string | null {
  if (!(error instanceof Error)) return null;
  const { code, detail } = error as Error & {
    code?: unknown;
    detail?: unknown;
  };
  const detailCode =
    detail && typeof detail === "object"
      ? (detail as { code?: unknown }).code
      : undefined;
  if (code !== RESOURCE_NOT_VISIBLE && detailCode !== RESOURCE_NOT_VISIBLE) {
    return null;
  }
  return t("resourceGrant.bindingRefused");
}
