// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useGlobalConfigStore } from "@/stores/global";

/** Key of the file preview switch inside the locale configuration. */
const DISABLE_FILE_PREVIEW_KEY = "DISABLE_FILE_PREVIEW";

/**
 * Decide whether file previews are replaced by downloads.
 *
 * The value comes from `custom.json`, where the web startup script writes a
 * boolean; a string is accepted for configurations edited by hand.
 */
export function parseFilePreviewDisabled(value: unknown): boolean {
  if (value === true) {
    return true;
  }
  return typeof value === "string" && value.trim().toLowerCase() === "true";
}

/**
 * Whether file previews are replaced by downloads for this deployment.
 *
 * The configuration is loaded before the first page render, so the value is
 * final on the first call. A missing value means the switch is off.
 */
export function useFilePreviewDisabled(): boolean {
  const { config } = useGlobalConfigStore();
  return parseFilePreviewDisabled(config[DISABLE_FILE_PREVIEW_KEY]);
}
