// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ChatMessageType } from "@/types/chat";
import type { AgentAutomationProposalData } from "@/types/agentAutomation";
import { agentAutomationService } from "@/services/agentAutomationService";

interface AutomationAnalysisRequest {
  conversationId?: number;
  agentId: number;
  message: string;
  modelId?: number | null;
}

export function canAnalyzeAutomationMessage(
  attachmentCount: number,
  agentId: number | null,
  message: string
): agentId is number {
  return attachmentCount === 0 && agentId !== null && Boolean(message);
}

export function createPreparingAutomationMessage(
  id: string,
  timestamp: Date
): ChatMessageType {
  return {
    id,
    role: "assistant",
    content: "",
    timestamp,
    isComplete: false,
    steps: [],
    automationProposal: { ui_state: "PREPARING" },
  };
}

export function resolveAutomationProposalMessage(
  messages: ChatMessageType[],
  messageId: string,
  proposal: AgentAutomationProposalData
): ChatMessageType[] {
  return messages.map((message) =>
    message.id === messageId
      ? {
          ...message,
          isComplete: true,
          automationProposal: proposal,
        }
      : message
  );
}

