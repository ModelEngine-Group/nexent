// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { queryClient } from "@/lib/queryClient";
import type { AuthInfoResponse } from "@/types/auth";

// Share one channel per tab so that our own saves do not echo back.
let channel: BroadcastChannel | undefined;

export function preferenceChannel() {
  if (typeof BroadcastChannel === "undefined") return;
  channel ??= new BroadcastChannel("nexent:conversation-model-preferences");
  return channel;
}

export function preferenceScope(id?: number) {
  const user = queryClient.getQueryData<AuthInfoResponse>(["currentUserInfo"])?.user;
  if (id && user) return JSON.stringify([user.tenantId, user.id, id]);
}
