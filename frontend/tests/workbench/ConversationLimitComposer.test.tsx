// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { AssistantRuntimeProvider, useLocalRuntime } from "@assistant-ui/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import i18next from "i18next";
import { useEffect } from "react";
import { I18nextProvider } from "react-i18next";
import { afterEach, expect, it, vi } from "vitest";
import { remoteChatModelAdapter } from "@/app/newchat/adapter/remote-chat-model-adapter";
import { Composer } from "@/app/newchat/assistant-ui/composer";
import { TooltipProvider } from "@/components/ui/tooltip";
import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";

vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({
    enableAidpKnowledge: false,
    isDeploymentReady: false,
  }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: null }),
}));
vi.mock("@/lib/session", () => ({
  hasAuthCookies: () => false,
  checkSessionValid: () => true,
  handleSessionExpired: vi.fn(),
}));

afterEach(() => vi.unstubAllGlobals());

function ChatComposer({
  conversationId,
  onSendSubmitting,
}: {
  conversationId?: number;
  onSendSubmitting?: () => void;
}) {
  const runtime = useLocalRuntime(remoteChatModelAdapter);
  useEffect(() => {
    runtime.thread.composer.setRunConfig({
      custom: { agentId: 7, threadId: conversationId?.toString() },
    });
  }, [runtime, conversationId]);
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <TooltipProvider>
        <Composer
          models={[]}
          chatMode="execution"
          showModelSelector={false}
          onSendSubmitting={onSendSubmitting}
        />
      </TooltipProvider>
    </AssistantRuntimeProvider>
  );
}

it.each([
  {
    language: "zh",
    resource: "conversations",
    conversationId: undefined,
    inputLabel: "对话输入",
    sendLabel: "发送",
    expected:
      "已达到每位用户可保留的会话上限（1 个）。请删除一个已有会话，再新建会话。",
  },
  {
    language: "en",
    resource: "conversation_turns",
    conversationId: 42,
    inputLabel: "Message input",
    sendLabel: "Send",
    expected:
      "This conversation has reached its turn limit (1). Start a new conversation to continue.",
  },
])(
  "shows $resource guidance under the composer in $language",
  async ({
    language,
    resource,
    conversationId,
    inputLabel,
    sendLabel,
    expected,
  }) => {
    const i18n = i18next.createInstance();
    await i18n.init({
      lng: language,
      keySeparator: false,
      defaultNS: "common",
      resources: { zh: { common: zh }, en: { common: en } },
    });
    const response = Promise.withResolvers<Response>();
    const fetchMock = vi.fn().mockReturnValue(response.promise);
    const onSendSubmitting = conversationId ? vi.fn() : undefined;
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(
      <I18nextProvider i18n={i18n} defaultNS="common">
        <QueryClientProvider client={new QueryClient()}>
          <ChatComposer
            conversationId={conversationId}
            onSendSubmitting={onSendSubmitting}
          />
        </QueryClientProvider>
      </I18nextProvider>
    );

    const input = screen.getByRole("textbox", { name: inputLabel });
    await user.type(input, "Keep my question");
    await user.click(screen.getByRole("button", { name: sendLabel }));

    const sending = i18n.t("chat.composer.sending");
    try {
      if (onSendSubmitting) {
        expect(await screen.findByText(sending)).toHaveAttribute("role", "status");
        expect(onSendSubmitting).toHaveBeenCalledOnce();
      } else {
        expect(screen.queryByText(sending)).not.toBeInTheDocument();
      }
    } finally {
      response.resolve(
        new Response(
          JSON.stringify({
            code: "120104",
            message: "Conversation limit",
            details: { resource, limit: 1, current_count: 1 },
          }),
          { status: 429 }
        )
      );
    }
    expect(await screen.findByRole("alert")).toHaveTextContent(expected);
    expect(screen.queryByText(sending)).not.toBeInTheDocument();
    expect(input).toHaveValue("Keep my question");
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/agent/run"),
      expect.objectContaining({ method: "POST" })
    );
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toMatchObject({
      query: "Keep my question",
      agent_id: 7,
      ...(conversationId ? { conversation_id: conversationId } : {}),
    });
  }
);
