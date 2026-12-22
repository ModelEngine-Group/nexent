// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState, type ReactNode } from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import AgentDebugPanel from "@/app/agents/[agentId]/components/debug/agent-debug";
import type { AgentDraft } from "@/stores/agentStore";
import type { ChatMode } from "@/app/newchat/assistant-ui/composer";
import { remoteChatModelAdapter } from "@/app/newchat/adapter/remote-chat-model-adapter";
import zh from "@/public/locales/zh/common.json";
import en from "@/public/locales/en/common.json";
import { useSourcesPanelState } from "@/app/newchat/ui/sources-panel-context";

function SourcesProbe({
  name,
  epoch,
  onOpen,
}: {
  name: string;
  epoch?: number;
  onOpen?: () => void;
}) {
  const panel = useSourcesPanelState(onOpen, epoch);
  return (
    <>
      <button
        onClick={() =>
          panel.open({
            messageId: name,
            groupId: "retrieval",
            sources: [],
            images: [],
          })
        }
      >
        Show {name} references
      </button>
      {panel.isOpen && (
        <div data-testid={`${name}-references`}>Reference details</div>
      )}
    </>
  );
}

const fixture = vi.hoisted(() => ({
  locale: "zh" as "zh" | "en",
  supportsPlanning: true,
  agentCore: "smolagents",
  agentId: 42 as number | null,
  editedAgent: {
    name: "Internal name",
    display_name: "Draft name",
    model_ids: [3],
  } as AgentDraft | null,
  runtime: {
    threads: { getState: () => ({ mainThreadId: "main" }) },
    thread: {
      cancelRun: vi.fn(),
      reset: vi.fn(),
      composer: { setRunConfig: vi.fn() },
    },
  },
}));

vi.mock("react-i18next", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-i18next")>()),
  useTranslation: () => ({
    t: (key: string) =>
      (
        (fixture.locale === "zh" ? zh : en) as unknown as Record<string, string>
      )[key] ?? key,
  }),
}));
vi.mock("@/stores/agentStore", () => ({
  useAgentStore: (selector: (state: typeof fixture) => unknown) =>
    selector(fixture),
}));
vi.mock("@assistant-ui/react", () => ({
  AssistantRuntimeProvider: ({ children }: { children: ReactNode }) => children,
  useLocalRuntime: () => fixture.runtime,
  useAui: () => ({}),
  useAuiState: () => false,
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({
    agentCore: fixture.agentCore,
    supportsPlanning: fixture.supportsPlanning,
  }),
}));
vi.mock("@/hooks/useConfig", () => ({ useConfig: () => ({}) }));
vi.mock("@/app/newchat/adapter/attachment-adapter", () => ({
  compositeAttachmentAdapter: {},
}));
vi.mock("@/app/newchat/adapter/server-dictation-adapter", () => ({
  ServerDictationAdapter: class {},
}));
vi.mock("@/app/newchat/adapter/remote-chat-model-adapter", () => ({
  remoteChatModelAdapter: { run: vi.fn() },
}));
vi.mock("@/app/newchat/assistant-ui/composer-tools", () => ({
  ComposerAttachment: () => null,
  ComposerDictation: () => null,
}));
vi.mock("@/app/newchat/assistant-ui/thread", () => ({
  Thread: ({
    chatMode,
    onChatModeChange,
    onSourcesPanelOpen,
    sourcesPanelCloseEpoch,
  }: {
    chatMode: ChatMode;
    onChatModeChange?: (mode: ChatMode) => void;
    onSourcesPanelOpen?: () => void;
    sourcesPanelCloseEpoch?: number;
  }) => (
    <>
      <input aria-label="Single draft" defaultValue="unsent draft" />
      <SourcesProbe
        name="single"
        epoch={sourcesPanelCloseEpoch}
        onOpen={onSourcesPanelOpen}
      />
      <button onClick={onSourcesPanelOpen}>Open single sources</button>
      <output data-testid="single-chat-mode">{chatMode}</output>
      <button
        onClick={() =>
          onChatModeChange?.(
            chatMode === "execution" ? "planning" : "execution"
          )
        }
      >
        Switch single mode
      </button>
    </>
  ),
}));
vi.mock("@/app/agents/[agentId]/components/debug/compare-panel", () => ({
  AgentDebugComparePanel: ({
    clearEpoch,
    chatMode,
    onChatModeChange,
    onSourcesPanelOpen,
    sourcesPanelCloseEpoch,
  }: {
    clearEpoch: number;
    chatMode: ChatMode;
    onChatModeChange: (mode: ChatMode) => void;
    onSourcesPanelOpen?: () => void;
    sourcesPanelCloseEpoch?: number;
  }) => (
    <>
      <output data-testid="compare-clear-epoch">{clearEpoch}</output>
      <SourcesProbe
        name="compare"
        epoch={sourcesPanelCloseEpoch}
        onOpen={onSourcesPanelOpen}
      />
      <button onClick={onSourcesPanelOpen}>Open compare sources</button>
      <output data-testid="compare-chat-mode">{chatMode}</output>
      <button
        onClick={() =>
          onChatModeChange(chatMode === "execution" ? "planning" : "execution")
        }
      >
        Switch compare mode
      </button>
    </>
  ),
}));

beforeEach(() => {
  vi.clearAllMocks();
  fixture.locale = "zh";
  fixture.agentCore = "smolagents";
  fixture.supportsPlanning = true;
  fixture.agentId = 42;
  fixture.editedAgent = {
    name: "Internal name",
    display_name: "Draft name",
    model_ids: [3],
  } as AgentDraft;
});

function ControlledPanel() {
  const [fullscreen, setFullscreen] = useState(false);
  const [compare, setCompare] = useState(false);
  const [open, setOpen] = useState(true);
  return (
    <>
      <style>{".hidden { display: none; }"}</style>
      <button onClick={() => setOpen(true)}>Reopen debug</button>
      {["Configure", "Publish"].map((label) => (
        <button
          key={label}
          onClick={() => {
            setFullscreen(false);
            setOpen(false);
          }}
        >
          {label}
        </button>
      ))}
      <div className={open ? "" : "hidden"}>
        <AgentDebugPanel
          isCompareMode={compare}
          isFullscreen={fullscreen}
          onToggleFullscreen={() => setFullscreen((value) => !value)}
          onCompareModeChange={setCompare}
          onClose={() => {
            setFullscreen(false);
            setOpen(false);
          }}
        />
      </div>
    </>
  );
}

it("automatically permits planning only for a confirmed supported deployment without starting a run", () => {
  const view = render(<ControlledPanel />);
  expect(screen.getByTestId("single-chat-mode")).toHaveTextContent("planning");
  expect(fixture.runtime.thread.composer.setRunConfig).toHaveBeenLastCalledWith(
    {
      custom: expect.objectContaining({
        agentId: 42,
        enablePlan: true,
        modelId: "3",
        planStore: expect.any(Object),
      }),
    }
  );
  fixture.supportsPlanning = false;
  view.rerender(<ControlledPanel />);
  expect(screen.getByTestId("single-chat-mode")).toHaveTextContent("execution");
  expect(fixture.runtime.thread.composer.setRunConfig).toHaveBeenLastCalledWith(
    {
      custom: expect.objectContaining({ enablePlan: false }),
    }
  );
  expect(fixture.runtime.thread.reset).not.toHaveBeenCalled();
  expect(fixture.runtime.thread.cancelRun).not.toHaveBeenCalled();
  expect(remoteChatModelAdapter.run).not.toHaveBeenCalled();
});

it("preserves automatic planning and unsent text across ordinary and compare views", () => {
  render(<ControlledPanel />);
  const draft = screen.getByRole("textbox", { name: "Single draft" });
  fireEvent.change(draft, { target: { value: "Keep this draft" } });
  fireEvent.click(screen.getByRole("button", { name: "切换对比模式" }));
  expect(screen.getByTestId("compare-chat-mode")).toHaveTextContent("planning");
  fireEvent.click(screen.getByRole("button", { name: "切换对比模式" }));
  expect(screen.getByTestId("single-chat-mode")).toHaveTextContent("planning");
  expect(draft).toBeVisible();
  expect(draft).toHaveValue("Keep this draft");
  expect(fixture.runtime.thread.reset).not.toHaveBeenCalled();
  expect(fixture.runtime.thread.cancelRun).not.toHaveBeenCalled();
  expect(remoteChatModelAdapter.run).not.toHaveBeenCalled();
});

it("shows a static title and toggles comparison both ways without replacing the single draft", async () => {
  render(<ControlledPanel />);
  const name = screen.getByText(zh["agent.debug.title"]);
  expect(name.closest("button")).toBeNull();
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  const toggle = screen.getByRole("button", { name: "切换对比模式" });
  expect(name.nextElementSibling?.contains(toggle)).toBe(true);
  expect(toggle).toHaveAttribute("aria-pressed", "false");
  fireEvent.mouseOver(toggle);
  expect(await screen.findByRole("tooltip")).toHaveTextContent("切换对比模式");
  fireEvent.mouseOut(toggle);
  const draft = screen.getByRole("textbox", { name: "Single draft" });
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByTestId("compare-clear-epoch")).toBeVisible();
  expect(draft).not.toBeVisible();
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-pressed", "false");
  expect(draft).toBeVisible();
  expect(draft).toHaveValue("unsent draft");
  expect(fixture.runtime.thread.reset).not.toHaveBeenCalled();
});

it("clears only the active mode using the new-conversation icon", () => {
  render(<ControlledPanel />);
  const clear = screen.getByRole("button", { name: zh["agent.debug.clear"] });
  expect(clear.querySelector("svg.lucide-square-pen")).toBeInTheDocument();
  fireEvent.click(clear);
  expect(fixture.runtime.thread.cancelRun).toHaveBeenCalledTimes(1);
  expect(fixture.runtime.thread.reset).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "切换对比模式" }));
  fireEvent.click(clear);
  expect(screen.getByTestId("compare-clear-epoch")).toHaveTextContent("1");
  expect(fixture.runtime.thread.reset).toHaveBeenCalledTimes(1);
});

it("closes debug from the rightmost X with its localized tooltip", async () => {
  render(<ControlledPanel />);
  const panel = screen.getByTestId("agent-debug-panel");
  const close = within(panel).getByRole("button", { name: "关闭调试" });
  expect(
    within(panel.querySelector("header")!).getAllByRole("button").at(-1)
  ).toBe(close);
  expect(close.querySelector("svg.lucide-x")).toBeInTheDocument();
  fireEvent.mouseOver(close);
  expect(await screen.findByRole("tooltip")).toHaveTextContent("关闭调试");
  fireEvent.click(close);
  expect(screen.getByTestId("agent-debug-panel")).not.toBeVisible();
});

it.each([false, true])(
  "closes references on a parent fullscreen transition without a toggle callback (compare=%s)",
  (compare) => {
    const view = render(
      <AgentDebugPanel isCompareMode={compare} isFullscreen />
    );
    const name = compare ? "compare" : "single";
    fireEvent.click(
      screen.getByRole("button", { name: `Show ${name} references` })
    );
    view.rerender(<AgentDebugPanel isCompareMode={compare} isFullscreen />);
    expect(screen.getByTestId(`${name}-references`)).toBeVisible();
    view.rerender(<AgentDebugPanel isCompareMode={compare} />);
    expect(screen.queryByTestId(`${name}-references`)).not.toBeInTheDocument();
    view.rerender(<AgentDebugPanel isCompareMode={compare} isFullscreen />);
    expect(screen.queryByTestId(`${name}-references`)).not.toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: `Show ${name} references` })
    );
    expect(screen.getByTestId(`${name}-references`)).toBeVisible();
    expect(fixture.runtime.thread.reset).not.toHaveBeenCalled();
    expect(fixture.runtime.thread.cancelRun).not.toHaveBeenCalled();
  }
);

it.each(["关闭调试", "Configure", "Publish"])(
  "closes mounted references after %s and reopening without resetting the draft",
  (exit) => {
    render(<ControlledPanel />);
    const draft = screen.getByRole("textbox", { name: "Single draft" });
    fireEvent.change(draft, { target: { value: "Keep this draft" } });
    fireEvent.click(
      screen.getByRole("button", { name: "Show single references" })
    );
    fireEvent.click(screen.getByRole("button", { name: "切换对比模式" }));
    fireEvent.click(
      screen.getByRole("button", { name: "Show compare references" })
    );
    fireEvent.click(screen.getByRole("button", { name: exit }));
    expect(screen.getByTestId("agent-debug-panel")).not.toBeVisible();
    expect(screen.queryByTestId("single-references")).not.toBeInTheDocument();
    expect(screen.queryByTestId("compare-references")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Reopen debug" }));
    expect(
      screen.getByRole("button", { name: zh["agent.debug.maximize"] })
    ).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "切换对比模式" }));
    expect(draft).toBeVisible();
    expect(draft).toHaveValue("Keep this draft");
    fireEvent.click(
      screen.getByRole("button", { name: "Show single references" })
    );
    expect(screen.getByTestId("single-references")).toBeVisible();
    expect(fixture.runtime.thread.reset).not.toHaveBeenCalled();
    expect(fixture.runtime.thread.cancelRun).not.toHaveBeenCalled();
    expect(remoteChatModelAdapter.run).not.toHaveBeenCalled();
  }
);

it("keeps fullscreen controls and English labels", () => {
  fixture.locale = "en";
  const onToggleFullscreen = vi.fn();
  const view = render(
    <AgentDebugPanel onToggleFullscreen={onToggleFullscreen} />
  );
  expect(
    screen.getByRole("button", { name: "Switch comparison mode" })
  ).toHaveAttribute("aria-pressed", "false");
  expect(
    screen.getByRole("button", { name: en["agent.page.panel.debug.closeAria"] })
  ).toBeInTheDocument();
  fireEvent.click(
    screen.getByRole("button", { name: en["agent.debug.maximize"] })
  );
  expect(onToggleFullscreen).toHaveBeenCalledTimes(1);
  view.rerender(
    <AgentDebugPanel isFullscreen onToggleFullscreen={onToggleFullscreen} />
  );
  fireEvent.click(
    screen.getByRole("button", { name: en["agent.debug.restore"] })
  );
  expect(onToggleFullscreen).toHaveBeenCalledTimes(2);
});

it.each([false, true])(
  "expands retrieval details without resetting state (compare=%s)",
  (compare) => {
    const onToggleFullscreen = vi.fn();
    const view = render(
      <AgentDebugPanel
        isCompareMode={compare}
        onToggleFullscreen={onToggleFullscreen}
      />
    );
    const open = screen.getByRole("button", {
      name: compare ? "Open compare sources" : "Open single sources",
    });
    fireEvent.click(open);
    expect(onToggleFullscreen).toHaveBeenCalledTimes(1);
    view.rerender(
      <AgentDebugPanel
        isCompareMode={compare}
        isFullscreen
        onToggleFullscreen={onToggleFullscreen}
      />
    );
    fireEvent.click(open);
    fireEvent.click(open);
    expect(onToggleFullscreen).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("textbox", { name: "Single draft" })).toHaveValue(
      "unsent draft"
    );
    expect(fixture.runtime.thread.reset).not.toHaveBeenCalled();
    expect(fixture.runtime.thread.cancelRun).not.toHaveBeenCalled();
    expect(remoteChatModelAdapter.run).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByRole("button", { name: zh["agent.debug.restore"] })
    );
    expect(onToggleFullscreen).toHaveBeenCalledTimes(2);
  }
);

it("allows retrieval opens when the fullscreen callback is omitted", () => {
  render(<AgentDebugPanel />);
  fireEvent.click(screen.getByRole("button", { name: "Open single sources" }));
  expect(screen.getByTestId("agent-debug-panel")).toBeInTheDocument();
});

it("closes visible and hidden reference drawers when restoring without losing the draft", () => {
  render(<ControlledPanel />);
  const draft = screen.getByRole("textbox", { name: "Single draft" });
  fireEvent.change(draft, { target: { value: "Keep this draft" } });
  fireEvent.click(
    screen.getByRole("button", { name: "Show single references" })
  );
  expect(screen.getByTestId("single-references")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "切换对比模式" }));
  fireEvent.click(
    screen.getByRole("button", { name: "Show compare references" })
  );
  expect(screen.getByTestId("compare-references")).toBeVisible();
  fireEvent.click(
    screen.getByRole("button", { name: zh["agent.debug.restore"] })
  );
  expect(screen.queryByTestId("single-references")).not.toBeInTheDocument();
  expect(screen.queryByTestId("compare-references")).not.toBeInTheDocument();
  fireEvent.click(
    screen.getByRole("button", { name: zh["agent.debug.maximize"] })
  );
  expect(screen.queryByTestId("compare-references")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "切换对比模式" }));
  expect(draft).toHaveValue("Keep this draft");
  fireEvent.click(
    screen.getByRole("button", { name: "Show single references" })
  );
  expect(screen.getByTestId("single-references")).toBeVisible();
  expect(fixture.runtime.thread.reset).not.toHaveBeenCalled();
  expect(fixture.runtime.thread.cancelRun).not.toHaveBeenCalled();
});

it("keeps the debug title and tolerates omitted optional callbacks", () => {
  fixture.editedAgent!.display_name = "";
  render(<AgentDebugPanel />);
  expect(screen.getByText(zh["agent.debug.title"])).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "切换对比模式" }));
  fireEvent.click(screen.getByRole("button", { name: "关闭调试" }));
  expect(screen.getByTestId("agent-debug-panel")).toBeInTheDocument();
});

it("renders the empty state without active header controls when no agent is selected", () => {
  fixture.agentId = null;
  fixture.editedAgent = null;
  render(<AgentDebugPanel />);
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
  expect(
    screen.getByText(zh["systemPrompt.nonEditing.subtitle"])
  ).toBeInTheDocument();
});

it.each(["smolagents", "jiuwen"])(
  "permits automatic planning in both debug views on %s",
  (core) => {
    fixture.agentCore = core;
    render(<ControlledPanel />);
    expect(screen.getByTestId("single-chat-mode")).toHaveTextContent(
      "planning"
    );
    expect(screen.getByTestId("compare-chat-mode")).toHaveTextContent(
      "planning"
    );
    expect(
      fixture.runtime.thread.composer.setRunConfig
    ).toHaveBeenLastCalledWith({
      custom: expect.objectContaining({ enablePlan: true }),
    });
    expect(remoteChatModelAdapter.run).not.toHaveBeenCalled();
  }
);
