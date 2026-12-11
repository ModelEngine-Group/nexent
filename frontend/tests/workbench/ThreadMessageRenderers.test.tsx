// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import Link from "next/link";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithRouter as render } from "../renderWithRouter";
import { beforeEach, expect, it, vi } from "vitest";
import {
  ThreadMessageRenderProvider,
  threadMessageRenderers,
} from "@/app/newchat/assistant-ui/thread-message-renderers";
import type { Agent, PublishedAgent } from "@/types/agentConfig";

const runtime = vi.hoisted(() => ({ state: {} as unknown }));
vi.mock("@assistant-ui/react", () => ({
  useAuiState: (selector: (state: unknown) => unknown) => selector(runtime.state),
}));

beforeEach(() => {
  runtime.state = {
    message: { metadata: { custom: {} }, content: [] },
    thread: { messages: [] },
  };
});

const agent = { id: 1, name: "First Agent" } as unknown as Agent;
function UserLeaf({ readOnly }: { readOnly?: boolean }) {
  const [value, setValue] = useState("");
  return (
    <input
      aria-label="Message local draft"
      disabled={readOnly}
      value={value}
      onChange={(event) => setValue(event.target.value)}
    />
  );
}
function AssistantLeaf({
  agent,
  readOnly,
  onSkillFileSelect,
  showAgentCreationResult = true,
  compactResourceCard,
}: {
  agent: Agent | PublishedAgent;
  readOnly?: boolean;
  onSkillFileSelect?: (path: string) => void;
  showAgentCreationResult?: boolean;
  compactResourceCard?: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  if (compactResourceCard) return <div>Updated resource card</div>;
  return (
    <div>
      <span>{agent.name}</span>
      {showAgentCreationResult && (
        <Link href="/agents/42">Open generated Agent</Link>
      )}
      <button
        disabled={readOnly}
        aria-expanded={expanded}
        onClick={() => setExpanded((value) => !value)}
      >
        Expand message
      </button>
      <button onClick={() => onSkillFileSelect?.("fixture.md")}>
        Select file
      </button>
    </div>
  );
}
it("keeps message state and DOM while applying current save locks, Agent and callback props", () => {
  const first = vi.fn(),
    second = vi.fn();
  const User = threadMessageRenderers.UserMessage,
    Assistant = threadMessageRenderers.AssistantMessage;
  const view = (
    readOnly: boolean,
    currentAgent: Agent,
    callback: (path: string) => void,
    showAgentCreationResult = true
  ) => (
    <ThreadMessageRenderProvider
      agent={currentAgent}
      showAgentCreationResult={showAgentCreationResult}
      readOnly={readOnly}
      UserMessage={UserLeaf}
      AssistantMessage={AssistantLeaf}
      onSkillFileSelect={callback}
    >
      <User />
      <Assistant />
    </ThreadMessageRenderProvider>
  );
  const { rerender } = render(view(false, agent, first));
  const draft = screen.getByRole("textbox", { name: "Message local draft" });
  const expand = screen.getByRole("button", { name: "Expand message" });
  fireEvent.change(draft, { target: { value: "Preserved message state" } });
  fireEvent.click(expand);
  rerender(view(true, agent, first));
  expect(screen.getByRole("textbox", { name: "Message local draft" })).toBe(
    draft
  );
  expect(draft).toHaveValue("Preserved message state");
  expect(draft).toBeDisabled();
  expect(expand).toHaveAttribute("aria-expanded", "true");
  expect(expand).toBeDisabled();
  expect(
    screen.getByRole("link", { name: "Open generated Agent" })
  ).toBeInTheDocument();
  rerender(view(false, agent, second, false));
  expect(
    screen.queryByRole("link", { name: "Open generated Agent" })
  ).toBeNull();
  expect(screen.getByRole("textbox", { name: "Message local draft" })).toBe(
    draft
  );
  expect(draft).toHaveValue("Preserved message state");
  rerender(view(false, agent, second));
  expect(
    screen.getByRole("link", { name: "Open generated Agent" })
  ).toBeInTheDocument();
  rerender(view(false, { ...agent, name: "Updated Agent" }, second));
  expect(screen.getByText("Updated Agent")).toBeVisible();
  expect(draft).toBeEnabled();
  expect(screen.getByRole("button", { name: "Expand message" })).toBe(expand);
  expect(expand).toHaveAttribute("aria-expanded", "true");
  fireEvent.click(screen.getByRole("button", { name: "Select file" }));
  expect(second).toHaveBeenCalledWith("fixture.md");
  expect(first).not.toHaveBeenCalled();
});

it("rejects rendering outside the message context", () => {
  const User = threadMessageRenderers.UserMessage;
  expect(() => render(<User />)).toThrow(
    "Thread message renderer provider is missing"
  );
});

it("hides the refresh request and pending reply and renders only the updated resource card", () => {
  const request = {
    id: "refresh",
    role: "user",
    metadata: { custom: { nl2agentCardAction: {
      type: "nl2agent_card_action",
      subtype: "requirement_resources",
      action: "refresh_user_confirmed_coverage",
    } } },
  };
  const reply = {
    parentId: request.id,
    content: [],
    status: { type: "running" },
    metadata: { custom: {} },
  };
  const { UserMessage, AssistantMessage } = threadMessageRenderers;
  const view = (showReply: boolean) => (
    <ThreadMessageRenderProvider agent={agent} UserMessage={UserLeaf} AssistantMessage={AssistantLeaf}>
      {showReply ? <AssistantMessage /> : <UserMessage />}
    </ThreadMessageRenderProvider>
  );

  runtime.state = { message: request, thread: { messages: [request] } };
  const { rerender } = render(view(false));
  expect(screen.queryByRole("textbox")).toBeNull();

  runtime.state = { message: reply, thread: { messages: [request, reply] } };
  rerender(view(true));
  expect(screen.queryByText(agent.name)).toBeNull();

  runtime.state = {
    message: { ...reply, metadata: { custom: { nl2a: { content: { subtype: "requirement_resources" } } } } },
    thread: { messages: [request, reply] },
  };
  rerender(view(true));
  expect(screen.getByText("Updated resource card")).toBeVisible();
  expect(screen.queryByText(agent.name)).toBeNull();

  runtime.state = {
    message: { ...reply, status: { type: "incomplete", reason: "error" } },
    thread: { messages: [request, reply] },
  };
  rerender(view(true));
  expect(screen.getByText(agent.name)).toBeVisible();
});
