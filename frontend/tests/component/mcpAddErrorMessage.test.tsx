// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { createInstance } from "i18next";
import { beforeAll, expect, it, vi } from "vitest";
import { getMcpAddErrorMessage } from "@/lib/mcpTools";
import en from "@/public/locales/en/common.json";
import { ApiError } from "@/services/api";

vi.mock("@/lib/logger", () => ({
  default: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), debug: vi.fn() },
}));

const detail = "OpenAPI service registration failed";
const i18n = createInstance();
beforeAll(async () => {
  await i18n.init({ lng: "en", resources: { en: { translation: en } } });
});

it("explains how to recover from an OpenAPI registration rejection", () => {
  expect(getMcpAddErrorMessage(new ApiError(400, detail), i18n.t)).toBe(
    "OpenAPI service registration failed. Check the OpenAPI JSON configuration and try again."
  );
});

it("distinguishes uncertain OpenAPI registration from a connection outage", () => {
  const error = new ApiError(503, "Could not confirm OpenAPI service registration");
  expect(getMcpAddErrorMessage(error, i18n.t)).toBe(
    en["mcpTools.add.error.openApiRegistrationUnavailable"]
  );
});

it.each([
  [500, detail, "add"],
  [400, detail, "install"],
  [400, "Another OpenAPI service registration failed", "add"],
] as const)("keeps the original %i message %s for %s", (code, msg, action) => {
  expect(getMcpAddErrorMessage(new ApiError(code, msg), i18n.t, action)).toBe(
    msg
  );
});
