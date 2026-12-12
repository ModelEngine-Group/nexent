// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { Chat } from "@/app/newchat/assistant-ui/chat";
import { createDeletedAgentPlaceholder } from "@/app/newchat/deletedAgentHistory";
import type { Agent } from "@/types/agentConfig";

vi.mock("@/app/newchat/assistant-ui/thread", () => ({
  Thread: ({
    readOnly,
    readOnlyReason,
    agent,
    conversationId,
  }: {
    readOnly?: boolean;
    readOnlyReason?: string;
    agent?: Agent;
    conversationId?: number;
  }) => (
    <div
      data-testid="thread"
      data-read-only={String(Boolean(readOnly))}
      data-read-only-reason={readOnlyReason ?? ""}
      data-agent-id={agent?.id ?? ""}
      data-conversation-id={conversationId ?? ""}
    />
  ),
}));

vi.mock("@/app/newchat/assistant-ui/agent-landing", () => ({
  AgentLandingPage: () => <div>Agent landing</div>,
}));

const liveAgent = {
  id: "7",
  name: "live",
  display_name: "Live",
  description: "",
  model: "m",
  max_step: 8,
  provide_run_summary: false,
  tools: [],
} as Agent;

it("renders the history Thread read-only for a deleted-agent placeholder", () => {
  render(
    <Chat
      selectedAgent={createDeletedAgentPlaceholder(8, "Deleted Agent")}
      readOnly
      readOnlyReason="该智能体已被删除，仅可查看历史消息"
      conversationId={285}
    />
  );

  const thread = screen.getByTestId("thread");
  expect(thread).toHaveAttribute("data-read-only", "true");
  expect(thread).toHaveAttribute(
    "data-read-only-reason",
    "该智能体已被删除，仅可查看历史消息"
  );
  expect(thread).toHaveAttribute("data-agent-id", "8");
  expect(thread).toHaveAttribute("data-conversation-id", "285");
  expect(screen.queryByText("Agent landing")).toBeNull();
});

it("renders the landing page when no agent is selected", () => {
  render(<Chat selectedAgent={null} />);
  expect(screen.getByText("Agent landing")).toBeInTheDocument();
  expect(screen.queryByTestId("thread")).toBeNull();
});

it("renders an editable Thread for a live agent", () => {
  render(<Chat selectedAgent={liveAgent} conversationId={100} />);
  const thread = screen.getByTestId("thread");
  expect(thread).toHaveAttribute("data-read-only", "false");
  expect(thread).toHaveAttribute("data-agent-id", "7");
});