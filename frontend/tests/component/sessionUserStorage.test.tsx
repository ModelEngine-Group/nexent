// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { afterEach, expect, test } from "vitest";
import { STORAGE_KEYS, USER_ROLES } from "@/const/auth";
import { removeUserFromStorage, saveUserToStorage } from "@/lib/session";

afterEach(removeUserFromStorage);

test("caches display fields while keeping password-change state in memory", () => {
  const displayUser = {
    id: "user-1",
    email: "user@example.test",
    username: "demo",
    role: USER_ROLES.USER,
  };

  for (const mustChangePassword of [true, false]) {
    saveUserToStorage({ ...displayUser, mustChangePassword });
    expect(JSON.parse(localStorage.getItem(STORAGE_KEYS.USER_INFO)!)).toEqual(
      displayUser
    );
  }
});
