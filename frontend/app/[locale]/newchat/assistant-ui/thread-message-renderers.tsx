// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import {
  createContext,
  useContext,
  type ComponentType,
  type PropsWithChildren,
} from "react";
import { useAuiState } from "@assistant-ui/react";
import type { Agent, PublishedAgent } from "@/types/agentConfig";
import { isCoverageRefreshAction } from "../ui/nl2agent-action-summary";

interface UserRenderProps {
  readOnly?: boolean;
  enableSkillDirectives?: boolean;
}

interface AssistantRenderProps {
  agent: Agent | PublishedAgent;
  conversationId?: number;
  showAgentCreationResult?: boolean;
  readOnly?: boolean;
  onSkillFileSelect?: (path: string) => void;
  compactResourceCard?: boolean;
}

interface MessageRenderState extends AssistantRenderProps {
  enableSkillDirectives?: boolean;
  UserMessage: ComponentType<UserRenderProps>;
  AssistantMessage: ComponentType<AssistantRenderProps>;
}

const MessageRenderContext = createContext<MessageRenderState | null>(null);

export function ThreadMessageRenderProvider({
  children,
  ...value
}: PropsWithChildren<MessageRenderState>) {
  return (
    <MessageRenderContext.Provider value={value}>
      {children}
    </MessageRenderContext.Provider>
  );
}

function useMessageRenderState() {
  const state = useContext(MessageRenderContext);
  if (!state) throw new Error("Thread message renderer provider is missing");
  return state;
}

function StableUserMessage() {
  const { UserMessage, readOnly, enableSkillDirectives } =
    useMessageRenderState();
  const isCoverageRefresh = useAuiState((s) =>
    isCoverageRefreshAction(s.message.metadata.custom?.nl2agentCardAction)
  );
  if (isCoverageRefresh) return null;
  return (
    <UserMessage
      readOnly={readOnly}
      enableSkillDirectives={enableSkillDirectives}
    />
  );
}

function StableAssistantMessage() {
  const {
    AssistantMessage,
    agent,
    conversationId,
    readOnly,
    onSkillFileSelect,
    showAgentCreationResult,
  } = useMessageRenderState();
  const presentation = useAuiState((s) => {
    const parent = s.thread.messages.find(
      (message) => message.id === s.message.parentId
    );
    if (
      parent?.role !== "user" ||
      !isCoverageRefreshAction(parent.metadata.custom?.nl2agentCardAction)
    ) {
      return "message";
    }
    if (
      (s.message.status?.type === "incomplete" &&
        s.message.status.reason === "error") ||
      s.message.content.some((part) => (part as { isError?: boolean }).isError)
    ) {
      return "message";
    }
    const card = s.message.metadata.custom?.nl2a as
      | { content?: { subtype?: string } }
      | undefined;
    return card?.content?.subtype === "requirement_resources"
      ? "card"
      : "hidden";
  });
  if (presentation === "hidden") return null;
  return (
    <AssistantMessage
      agent={agent}
      conversationId={conversationId}
      showAgentCreationResult={showAgentCreationResult}
      readOnly={readOnly}
      onSkillFileSelect={onSkillFileSelect}
      compactResourceCard={presentation === "card"}
    />
  );
}

/** Component types remain stable while the provider delivers current render props. */
export const threadMessageRenderers = {
  UserMessage: StableUserMessage,
  AssistantMessage: StableAssistantMessage,
};
