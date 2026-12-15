// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { AssistantRuntimeProvider } from "@assistant-ui/react";
import { act, render, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useVersionCompareRuntime } from "@/app/agents/versions/useVersionCompareRuntime";

vi.mock("@/app/newchat/adapter/remote-chat-model-adapter", () => ({
  remoteChatModelAdapter: {
    run: async () => ({ content: [{ type: "text", text: "Answer" }] }),
  },
}));

afterEach(() => {
  localStorage.removeItem("agent-version-compare:v2:7:3:4");
});

function openComparison() {
  let current: ReturnType<typeof useVersionCompareRuntime>;
  function Comparison() {
    current = useVersionCompareRuntime({
      agentId: 7,
      leftVersionNo: 3,
      rightVersionNo: 4,
      open: true,
    });
    return (
      <>
        <AssistantRuntimeProvider runtime={current.leftRuntime} />
        <AssistantRuntimeProvider runtime={current.rightRuntime} />
      </>
    );
  }
  const { unmount } = render(<Comparison />);
  return {
    get current() {
      return current;
    },
    unmount,
  };
}

it("restores both sides' message timestamps after reopening a settled comparison", async () => {
  const first = openComparison();
  await waitFor(() => expect(first.current.isCompareReady).toBe(true));
  act(() => {
    expect(first.current.runCompare("Question", {})).toBe(true);
  });
  const sides = ["leftRuntime", "rightRuntime"] as const;
  await waitFor(() => {
    for (const side of sides) {
      const state = first.current[side].thread.getState();
      expect(state.isRunning).toBe(false);
      expect(state.messages.map((message) => message.role)).toEqual([
        "user",
        "assistant",
      ]);
    }
  });
  const timestamps = (
    comparison: ReturnType<typeof useVersionCompareRuntime>
  ) =>
    sides.map((side) =>
      comparison[side].thread
        .getState()
        .messages.map((message) => message.createdAt.getTime())
    );
  const expected = timestamps(first.current);
  first.unmount();

  const reopened = openComparison();
  await waitFor(() => expect(reopened.current.isCompareReady).toBe(true));
  expect(timestamps(reopened.current)).toEqual(expected);
  reopened.unmount();
});
