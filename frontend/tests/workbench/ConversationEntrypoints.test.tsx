// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach, expect, it, vi } from "vitest";
import { render, waitFor } from "@testing-library/react";
import { useConversationRouteGuard } from "@/features/workbench/hooks/useConversationRouteGuard";
import { conversationService } from "@/services/conversationService";

const navigation = vi.hoisted(() => ({ replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => navigation,
  useParams: () => ({ locale: "zh" }),
}));
// Mirror the real deployment knob instead of an identity stub: with a non-empty
// basePath the helper prepends it, which is exactly what must NOT reach the
// Next.js router (the router adds the prefix itself).
vi.mock("@/lib/basePath", () => ({
  withBasePath: (path: string) =>
    path.startsWith("/nexent") ? path : `/nexent${path}`,
}));
vi.mock("@/services/conversationService", () => ({
  conversationService: { getById: vi.fn() },
}));

function Guard({ expected }: { expected: "agent_chat" | "workbench" }) {
  useConversationRouteGuard(expected);
  return null;
}

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState({}, "", "/zh/newchat?conversation_id=42");
});

it("routes historical Workbench chats out of Start Chat", async () => {
  vi.mocked(conversationService.getById).mockResolvedValue({
    workbench_config: { mode: "single_agent_chat" },
  } as Awaited<ReturnType<typeof conversationService.getById>>);
  render(<Guard expected="agent_chat" />);
  await waitFor(() =>
    expect(navigation.replace).toHaveBeenCalledWith(
      "/zh/workbench?conversation_id=42"
    )
  );
});

it("routes ordinary Agent chats out of Workbench", async () => {
  vi.mocked(conversationService.getById).mockResolvedValue({
    workbench_config: null,
  } as Awaited<ReturnType<typeof conversationService.getById>>);
  render(<Guard expected="workbench" />);
  await waitFor(() =>
    expect(navigation.replace).toHaveBeenCalledWith(
      "/zh/newchat?conversation_id=42"
    )
  );
});

it("hands the router an app-internal path under subpath deployments", async () => {
  // Regression: the Next.js router prepends the configured basePath itself.
  // A manually prefixed href here produced /nexent/nexent/zh/workbench -> 404
  // for automation-task detail links on subpath deployments.
  window.history.replaceState(
    {},
    "",
    "/nexent/zh/newchat?conversation_id=42"
  );
  vi.mocked(conversationService.getById).mockResolvedValue({
    workbench_config: { mode: "single_agent_chat" },
  } as Awaited<ReturnType<typeof conversationService.getById>>);
  render(<Guard expected="agent_chat" />);
  await waitFor(() =>
    expect(navigation.replace).toHaveBeenCalledWith(
      "/zh/workbench?conversation_id=42"
    )
  );
  const href = navigation.replace.mock.calls[0][0] as string;
  expect(href.startsWith("/nexent")).toBe(false);
});
