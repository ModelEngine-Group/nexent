// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { Page } from "playwright/test";

/** Send an API request using the same-origin browser session. */
export function browserApi(page: Page, path: string, method = "GET", data?: object) {
  return page.evaluate(async ({ path, method, data }) => {
    const response = await fetch(path, {
      method,
      credentials: "same-origin",
      ...(data === undefined ? {} : {
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data),
      }),
    });
    return {
      status: response.status,
      ok: response.ok,
      data: response.ok && response.headers.get("content-type")?.includes("application/json")
        ? await response.json()
        : null,
    };
  }, { path, method, data });
}
