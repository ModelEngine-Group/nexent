// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { withBasePath } from "@/lib/basePath";

export const REQUIRED_PASSWORD_CHANGE_PATH = "/change-password";
export const PASSWORD_CHANGE_REQUIRED = "PASSWORD_CHANGE_REQUIRED";

export function redirectToRequiredPasswordChange() {
  if (typeof window === "undefined") return;
  const locale = document.documentElement.lang === "en" ? "en" : "zh";
  const destination = withBasePath(
    "/" + locale + REQUIRED_PASSWORD_CHANGE_PATH
  );
  if (window.location.pathname.replace(/\/$/, "") !== destination) {
    window.location.replace(destination);
  }
}
