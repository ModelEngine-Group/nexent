// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, it } from "vitest";
import { getVersionModelChoices } from "@/app/agents/versions/versionModelChoices";

const second = { id: "22", name: "Second" };
const third = { id: "33", name: "Third" };
const catalog = new Map([
  [third.id, third],
  [second.id, second],
]);

it("skips a deleted default and keeps the version's configured order", () => {
  expect(getVersionModelChoices(catalog, [11, 22, 33])).toEqual({
    versionModels: [second, third],
    modelId: "22",
  });
});

it("keeps a preferred model only while it belongs to the version and catalog", () => {
  const ids = [22, 33];
  expect(getVersionModelChoices(catalog, ids, "33").modelId).toBe("33");
  const refreshed = new Map(catalog);
  refreshed.delete("33");
  expect(getVersionModelChoices(refreshed, ids, "33")).toEqual({
    versionModels: [second],
    modelId: "22",
  });
  expect(getVersionModelChoices(catalog, [22], "33").modelId).toBe("22");
});

it("does not substitute an unrelated tenant model when all configured models were deleted", () => {
  expect(getVersionModelChoices(catalog, [11], "11")).toEqual({
    versionModels: [],
    modelId: undefined,
  });
});
