// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useState, type ReactNode } from "react";
import { App } from "antd";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import AgentEditor from "@/app/agents/[agentId]/page";
import { ConversationModelParameterSummary } from "@/components/model/ConversationModelParameters";
import { useAgentStore } from "@/stores/agentStore";
import { render } from "./resourceDrawerTestUtils";

const mocks = vi.hoisted(() => ({
  router: { back: vi.fn(), replace: vi.fn() },
  reset: vi.fn(),
  mountAssistant: vi.fn(),
  unmountAssistant: vi.fn(),
  getModelOutlet: vi.fn(),
  resetFlow: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ agentId: "42", locale: "en" }),
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => mocks.router,
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/stores/agentStore", async () => {
  const { create } = await import("zustand");
  const useAgentStore = create<{
    currentAgentId: number | null;
    reset: () => void;
  }>((set) => ({
    currentAgentId: 42,
    reset: () => {
      mocks.reset();
      set({ currentAgentId: null });
    },
  }));
  return { useAgentStore };
});
vi.mock("@/hooks/agent/useAgentEditorDraft", () => ({
  useAgentEditorDraft: () => ({ isLoading: false, error: null }),
}));
vi.mock("@/hooks/agent/useAgentInfo", () => ({
  useAgentInfo: () => ({ agentInfo: null, refetch: vi.fn() }),
}));
vi.mock("@/hooks/agent/useAgentVersionDetail", () => ({
  useAgentVersionDetail: () => ({ agentVersionDetail: null }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: null }),
}));
vi.mock("@/contexts/nl2AgentFlow", () => ({
  Nl2AgentFlowProvider: ({ children }: { children: ReactNode }) => (
    <>{children}</>
  ),
  useNl2AgentFlow: () => ({ resetFlow: mocks.resetFlow, sessionGeneration: 0 }),
}));
vi.mock("@/app/agents/[agentId]/agent-config", () => ({
  default: () => null,
}));
vi.mock("@/app/agents/agent-version", () => ({
  default: () => null,
}));
vi.mock("@/app/agents/[agentId]/components/debug/agent-debug", () => ({
  default: () => null,
}));
vi.mock("@/app/agents/[agentId]/components/agent-editor-split", () => ({
  AgentEditorSplit: ({
    children,
    panel,
  }: {
    children: ReactNode;
    panel: ReactNode;
  }) => (
    <>
      {panel}
      {children}
    </>
  ),
}));
vi.mock("@/services/modelProfileService", () => ({
  getModelOutlet: mocks.getModelOutlet,
}));
vi.mock("@/app/newchat/assistant-ui/nl2agent-chat-panel", () => ({
  Nl2AgentChatPanel: ({ agentId }: { agentId: number | null }) => {
    const [modelId, setModelId] = useState(7);
    useEffect(() => {
      mocks.mountAssistant(agentId);
      return () => mocks.unmountAssistant(agentId);
    }, [agentId]);
    return (
      <div data-testid="generation-assistant">
        <button type="button" onClick={() => setModelId(9)}>
          Select model 9
        </button>
        <ConversationModelParameterSummary
          draftScope={`thread-${agentId ?? "unselected"}`}
          modelId={modelId}
        />
      </div>
    );
  },
}));

beforeEach(() => {
  useAgentStore.setState({ currentAgentId: 42 });
  mocks.getModelOutlet.mockImplementation(
    (_modelId: number, signal: AbortSignal) =>
      new Promise((_resolve, reject) => {
        signal.addEventListener("abort", () => reject(signal.reason), {
          once: true,
        });
      })
  );
});

it.each([
  ["history", new URL("/en/workbench", window.location.origin).href],
  ["list", "https://external.example/"],
])(
  "stops the assistant before clearing the draft and returning through %s",
  async (destination, referrer) => {
    const referrerSpy = vi
      .spyOn(document, "referrer", "get")
      .mockReturnValue(referrer);
    const historySpy = vi
      .spyOn(window.history, "length", "get")
      .mockReturnValue(2);
    try {
      render(
        <App>
          <AgentEditor />
        </App>
      );
      await waitFor(() => expect(mocks.getModelOutlet).toHaveBeenCalledOnce());
      expect(mocks.getModelOutlet.mock.calls[0][0]).toBe(7);

      fireEvent.click(screen.getByRole("button", { name: "Select model 9" }));
      await waitFor(() =>
        expect(mocks.getModelOutlet).toHaveBeenCalledTimes(2)
      );
      const [modelId, signal] = mocks.getModelOutlet.mock.calls[1];
      expect(modelId).toBe(9);
      expect(signal.aborted).toBe(false);

      fireEvent.click(screen.getByRole("button", { name: "common.back" }));

      // The router spies leave this page mounted so any remount during the reset is observable.
      expect(mocks.unmountAssistant).toHaveBeenCalledExactlyOnceWith(42);
      expect(mocks.mountAssistant).toHaveBeenCalledExactlyOnceWith(42);
      expect(mocks.reset).toHaveBeenCalledOnce();
      expect(mocks.unmountAssistant).toHaveBeenCalledBefore(mocks.reset);
      expect(
        screen.queryByTestId("generation-assistant")
      ).not.toBeInTheDocument();
      expect(signal.aborted).toBe(true);
      expect(mocks.getModelOutlet).toHaveBeenCalledTimes(2);
      if (destination === "history") {
        expect(mocks.router.back).toHaveBeenCalledOnce();
        expect(mocks.router.replace).not.toHaveBeenCalled();
      } else {
        expect(mocks.router.replace).toHaveBeenCalledExactlyOnceWith(
          "/en/agents"
        );
        expect(mocks.router.back).not.toHaveBeenCalled();
      }
    } finally {
      referrerSpy.mockRestore();
      historySpy.mockRestore();
    }
  }
);
