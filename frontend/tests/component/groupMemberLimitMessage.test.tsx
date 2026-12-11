// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import i18next from "i18next";
import { describe, expect, it, vi } from "vitest";

import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";

// The module imports antd and react-i18next for its React helpers; only the
// message function is exercised here.
vi.mock("antd", () => ({ message: {} }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: vi.fn() }) }));

import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";

const translate = (key: string, options?: Record<string, unknown>) =>
  options ? `${key}${JSON.stringify(options)}` : key;

const fullGroup = {
  code: "120104",
  message: "Group member limit reached: maximum 1000 members per group",
  details: {
    resource: "group_members",
    scope: "group",
    limit: 1000,
    current_count: 1000,
  },
};

describe("group member limit message", () => {
  it("names the configured maximum for a full group", () => {
    expect(getTenantResourceLimitMessage(fullGroup, translate)).toBe(
      'tenantResources.limit.groupMembers{"limit":1000}'
    );
  });

  it("recognizes the limit on a failed row of the batch member add", () => {
    // The batch endpoint reports one failed row per group instead of failing
    // the whole call; a full group carries the structured limit on that row.
    const failedRow = {
      group_id: 7,
      user_id: "member-1",
      error: fullGroup.message,
      code: "120104",
      details: fullGroup.details,
    };

    expect(getTenantResourceLimitMessage(failedRow, translate)).toBe(
      'tenantResources.limit.groupMembers{"limit":1000}'
    );
  });

  it("leaves an ordinary failure and other answers alone", () => {
    expect(
      getTenantResourceLimitMessage(
        { group_id: 7, user_id: "member-1", error: "Group 7 not found" },
        translate
      )
    ).toBeNull();
    expect(
      getTenantResourceLimitMessage(new Error("Network Error"), translate)
    ).toBeNull();
    expect(getTenantResourceLimitMessage(undefined, translate)).toBeNull();
  });

  it("does not confuse the member limit with the tenant group quota", () => {
    expect(
      getTenantResourceLimitMessage(
        { ...fullGroup, details: { resource: "groups", limit: 1000 } },
        translate
      )
    ).toBe('tenantResources.limit.groups{"limit":1000}');
  });
});

// The member limit message and the copy of the setting that controls it are
// shown to the user, so both languages must carry them with the placeholders
// the UI fills in.
const GROUP_MEMBER_LIMIT_KEYS = [
  "tenantResources.limit.groupMembers",
  "systemConfig.param.MAX_GROUP_MEMBERS.label",
  "systemConfig.param.MAX_GROUP_MEMBERS.desc",
  "systemConfig.effect.addGroupMember",
];

describe("group member limit copy", () => {
  it("exists in English and Chinese", () => {
    for (const key of GROUP_MEMBER_LIMIT_KEYS) {
      expect(
        en[key as keyof typeof en],
        `English copy is missing: ${key}`
      ).toEqual(expect.any(String));
      expect(
        zh[key as keyof typeof zh],
        `Chinese copy is missing: ${key}`
      ).toEqual(expect.any(String));
    }
  });

  it.each([
    ["en", en, "Group member limit reached: maximum 3 members per user group"],
    ["zh", zh, "用户组成员数已达到上限：每个用户组最多 3 名成员"],
  ] as const)("names the limit in %s", async (_locale, resources, expected) => {
    // The locale files use flat keys that contain dots, as the application does.
    const instance = i18next.createInstance();
    await instance.init({
      lng: "en",
      defaultNS: "common",
      keySeparator: false,
      resources: { en: { common: resources } },
    });

    expect(instance.t("tenantResources.limit.groupMembers", { limit: 3 })).toBe(
      expected
    );
  });
});
