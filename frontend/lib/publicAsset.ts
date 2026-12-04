// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { BASE_PATH, withBasePath } from "@/lib/basePath";

const BRANDING_IMAGES = new Set([
  "/modelengine-logo.png",
  "/modelengine-logo2.png",
  "/browser-tab-logo.png",
  "/browser-tab-logo.jpg",
  "/home-logo.png",
  "/home-logo.jpg",
]);

let brandETag: string | null = null;

export function getBrandETag() {
  return brandETag;
}

export function setBrandETag(value: string | null) {
  brandETag = value && /^"[a-f0-9]{32}"$/.test(value) ? value : null;
}

export function brandingAsset(path: string): string {
  return `${BASE_PATH}/api/web_branding/assets${path}`;
}

export function publicAsset(path: string): string {
  if (BRANDING_IMAGES.has(path.split("?", 1)[0])) {
    if (brandETag) {
      path += (path.includes("?") ? "&" : "?") + "rev=" + brandETag.slice(1, -1);
    }
    return brandingAsset(path);
  }
  return withBasePath(path);
}
