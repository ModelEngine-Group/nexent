// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, within } from "@testing-library/react";
import type { ReactNode } from "react";
import AgentSetupOrchestrator from "@/app/[locale]/agents/[agentId]/page";

// The draft loader is an external boundary of the version-switch guard.
vi.mock('@/hooks/agent/useAgentEditorDraft', () => ({
  useAgentEditorDraft: () => ({ isLoading: false, error: null }),
}));

const mocks = vi.hoisted(() => {
  const storeState = {
    currentAgentId: null,
    isReadOnly: false,
    initialize: vi.fn(),
    reset: vi.fn(),
  };
  return {
    useAgentVersionDetail: vi.fn(),
    useAgentInfo: vi.fn(),
    storeState,
    agentIdParam: null as string | null,
  };
});

vi.mock("@/hooks/agent/useAgentVersionDetail", () => ({
  useAgentVersionDetail: (...args: unknown[]) =>
    mocks.useAgentVersionDetail(...args),
}));

vi.mock("@/hooks/agent/useAgentInfo", () => ({
  useAgentInfo: (...args: unknown[]) => mocks.useAgentInfo(...args),
}));

vi.mock("@/stores/agentStore", () => {
  const useAgentStore = (selector: (state: unknown) => unknown) =>
    selector(mocks.storeState);
  (useAgentStore as unknown as { getState: () => unknown }).getState = () =>
    mocks.storeState;
  return { useAgentStore };
});

vi.mock("next/navigation", () => ({
  useParams: () => ({ agentId: mocks.agentIdParam, locale: 'en' }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@tanstack/react-query", () => ({
  useQueryClient: () => ({ invalidateQueries: vi.fn() }),
}));

vi.mock("react-i18next", async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-i18next')>()),
  useTranslation: () => ({
    t: (key: string, fallback?: unknown) =>
      typeof fallback === "string" ? fallback : key,
  }),
}));

vi.mock("antd", async (importOriginal) => {
  const actual = await importOriginal<typeof import("antd")>();
  const Box = ({ children }: { children?: ReactNode }) => <div>{children}</div>;
  return {
    ...actual,
    Button: Box, Spin: Box, Switch: Box, Tour: Box,
    App: { useApp: () => ({ message: { error: vi.fn() } }) },
    Modal: ({ open, children }: any) => open ? <div>{children}</div> : null,
  };
});

vi.mock("lucide-react", async (importOriginal) => {
  const actual = await importOriginal<typeof import("lucide-react")>();
  const Icon = () => <span aria-hidden="true" />;
  return {
    ...actual,
    History: Icon,
    Maximize2: Icon,
    Minimize2: Icon,
    Pencil: Icon,
    RefreshCw: Icon,
    Sparkles: Icon,
    X: Icon,
    ArrowLeft: Icon,
    GitBranch: Icon,
  };
});

vi.mock("@/services/agentConfigService", () => ({
  searchAgentInfo: vi.fn().mockResolvedValue({ success: true, data: { id: '202' } }),
}));

vi.mock('@/components/providers/AuthorizationProvider', () => ({
  useAuthorizationContext: () => ({ user: { tenantId: 'unit-tenant', role: 'ADMIN' } }),
}));

vi.mock("@/lib/logger", () => ({
  default: { warn: vi.fn(), error: vi.fn(), info: vi.fn(), debug: vi.fn() },
}));

vi.mock("@/app/[locale]/agents/agent-selector-header", () => ({
  default: () => <div data-testid="agent-selector-header" />,
}));

vi.mock("@/app/[locale]/agents/[agentId]/agent-config", () => ({
  default: () => <div data-testid="agent-config" />,
}));

vi.mock("@/app/[locale]/agents/agent-version", () => ({
  default: () => <div data-testid="agent-version" />,
}));

vi.mock("@/app/[locale]/agents/[agentId]/components/debug/agent-debug", () => ({
  default: () => <div data-testid="agent-debug" />,
}));

vi.mock("@/app/[locale]/newchat/assistant-ui/nl2agent-chat-panel", () => ({
  Nl2AgentChatPanel: () => <div data-testid="nl2agent-chat-panel" />,
}));

vi.mock("@/contexts/nl2AgentFlow", () => ({
  Nl2AgentFlowProvider: ({ children }: { children?: ReactNode }) => (
    <>{children}</>
  ),
  useNl2AgentFlow: () => ({
    agentId: null,
    completionSyncFailed: false,
    isComposerDisabled: false,
    isFormLocked: false,
    markCompletionSynced: vi.fn(),
    markCompletionSyncFailed: vi.fn(),
    markGenerationCompleted: vi.fn(),
    markGenerationStopped: vi.fn(),
    markRunFinished: vi.fn(),
    markRunStarted: vi.fn(),
    markPromptGenerationFailed: vi.fn(),
    requestConfigFocus: vi.fn(),
    resetFlow: vi.fn(),
    sessionGeneration: 0,
  }),
}));

function hasHiddenMainContent(container: HTMLElement): boolean {
  return Array.from(container.querySelectorAll("div")).some(
    (el) => el.style.visibility === "hidden"
  );
}

describe("Agent 配置页版本切换守卫 shouldFetchVersionDetail", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.agentIdParam = null;
    mocks.storeState.currentAgentId = null;
    mocks.storeState.isReadOnly = false;
  });

  it("UT-FE-AUTO-583566BA85F098F1 切换进行中 isRequestedAgentLoading=true 时跳过旧 Agent 版本详情加载", () => {
    mocks.storeState.currentAgentId = 101;
    mocks.agentIdParam = "202";

    mocks.useAgentInfo.mockReturnValue({
      agentInfo: { id: "101", name: "AgentA", current_version_no: 7 },
      refetch: vi.fn(),
    });
    mocks.useAgentVersionDetail.mockReturnValue({ agentVersionDetail: null });

    const { container } = render(<AgentSetupOrchestrator />);

    expect(mocks.useAgentInfo).toHaveBeenCalledWith(101);
    expect(mocks.useAgentVersionDetail).toHaveBeenCalledWith(101, 7, false);
    expect(hasHiddenMainContent(container)).toBe(true);
    expect(within(container).queryByText("v7")).toBeNull();
  });

  it("切换完成后按新 Agent 当前版本号加载并在标题旁显示版本名称", () => {
    mocks.storeState.currentAgentId = 202;
    mocks.agentIdParam = "202";

    mocks.useAgentInfo.mockReturnValue({
      agentInfo: { id: "202", name: "AgentB", current_version_no: 9 },
      refetch: vi.fn(),
    });
    mocks.useAgentVersionDetail.mockReturnValue({
      agentVersionDetail: { version: { version_name: "Production" } },
    });

    const { container, getByTestId } = render(<AgentSetupOrchestrator />);

    expect(mocks.useAgentInfo).toHaveBeenCalledWith(202);
    expect(mocks.useAgentVersionDetail).toHaveBeenCalledWith(202, 9, true);
    expect(hasHiddenMainContent(container)).toBe(false);
    const header = within(getByTestId("agent-config-page-tabs"));
    const heading = header.getByRole("heading");
    const versionText = header.getByText("v9 · Production");
    const versionTag = versionText.parentElement;
    const versionIcon = versionText.previousElementSibling;
    expect(heading.parentElement?.nextElementSibling).toBe(versionTag);
    expect(versionTag?.classList.contains("ant-tag")).toBe(true);
    expect(versionIcon?.classList.contains("lucide-tag")).toBe(true);
    expect(versionIcon?.getAttribute("aria-hidden")).toBe("true");
  });

  it("版本名称缺失时显示版本号，未发布时隐藏版本标签", () => {
    mocks.storeState.currentAgentId = 202;
    mocks.agentIdParam = "202";
    mocks.useAgentInfo.mockReturnValue({
      agentInfo: { id: "202", name: "AgentB", current_version_no: 9 },
      refetch: vi.fn(),
    });
    mocks.useAgentVersionDetail.mockReturnValue({ agentVersionDetail: null });

    const { getByTestId, rerender } = render(<AgentSetupOrchestrator />);
    const header = within(getByTestId("agent-config-page-tabs"));
    expect(header.getByRole("heading").parentElement?.nextElementSibling?.textContent).toBe("v9");

    mocks.useAgentInfo.mockReturnValue({
      agentInfo: { id: "202", name: "AgentB", current_version_no: 0 },
      refetch: vi.fn(),
    });
    rerender(<AgentSetupOrchestrator />);
    expect(mocks.useAgentVersionDetail).toHaveBeenLastCalledWith(202, null, false);
    expect(header.getByRole("heading").parentElement?.nextElementSibling).toBeNull();
  });
});
