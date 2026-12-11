// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import i18n from "i18next";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";
import { a2aClientService } from "@/services/a2aService";

vi.mock("@/lib/logger", () => ({ default: { error: vi.fn() } }));

beforeEach(async () => {
  await i18n.init({
    lng: "zh",
    fallbackLng: "en",
    keySeparator: false,
    resources: { zh: { translation: zh }, en: { translation: en } },
  });
});

afterEach(() => vi.unstubAllGlobals());

describe("A2A chat runtime metadata", () => {
  it.each([
    ["unset", undefined, { message: "Hello" }],
    ["empty", {}, { message: "Hello" }],
    [
      "configured",
      { locale: "zh" },
      { message: "Hello", metadata: { locale: "zh" } },
    ],
  ] as const)("sends the expected payload when metadata is %s", async (_label, metadata, payload) => {
    const request = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ status: "success", data: { text: "Hi" } })),
    );
    vi.stubGlobal("fetch", request);

    const result = await a2aClientService.sendChatMessage("30", "Hello", metadata);

    expect(result).toEqual({ success: true, data: { text: "Hi" } });
    expect(JSON.parse(request.mock.calls[0][1].body)).toEqual(payload);
  });
});

describe.each(["zh", "en"])("A2A chat errors in %s", (locale) => {
  it.each([
    [
      "Configured credentials do not satisfy the Agent Card security requirements",
      "a2a.service.chatCredentialsRequired",
    ],
    [
      "External agent authentication failed (HTTP 401). Check the configured security credentials.",
      "a2a.service.chatCredentialsRejected",
    ],
    ["External agent request failed (HTTP 503)", "a2a.service.chatFailed"],
  ])("maps %s to a localized message", async (message, key) => {
    await i18n.changeLanguage(locale);
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ message }), { status: 400 }),
      ),
    );

    const result = await a2aClientService.sendChatMessage("30", "Hello");
    expect(result).toEqual({ success: false, message: i18n.t(key) });
    expect(result.message).not.toBe(key);
  });
});
