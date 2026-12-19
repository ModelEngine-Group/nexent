// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export function conversationRoute(conversationId?: string) {
  const url = new URL(window.location.href);
  url.searchParams.delete("thread_id");
  url.searchParams.delete("conversation_id");
  if (conversationId && /^[1-9]\d*$/.test(conversationId)) {
    url.searchParams.delete("agent_id");
    url.searchParams.set("conversation_id", conversationId);
  }
  return url;
}

// Preserve the mounted composer and its draft when a thread acquires a server ID.
export function replaceConversationRoute(conversationId?: string) {
  const url = conversationRoute(conversationId);
  if (url.href !== window.location.href) {
    window.history.replaceState(window.history.state, "", url);
  }
}
