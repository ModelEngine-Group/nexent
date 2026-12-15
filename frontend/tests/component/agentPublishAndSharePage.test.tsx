// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { screen, waitFor } from "@testing-library/dom";
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AgentVersionPubulishModal from "../../app/[locale]/agents/versions/AgentVersionPubulishModal";
import AgentEditorPage from "../../app/[locale]/agents/[agentId]/page";
import { searchAgentInfo } from "@/services/agentConfigService";
import { publishVersion } from "@/services/agentVersionService";

vi.mock("next/navigation", () => ({
  useParams: () => ({ agentId: "41", locale: "zh" }),
  useSearchParams: () => new URLSearchParams(),
  // Routed pages reach these through the shared shell / publish flow.
  usePathname: () => "/zh/agents",
  useRouter: () => ({
    push: () => undefined,
    replace: () => undefined,
    prefetch: () => undefined,
    back: () => undefined,
    forward: () => undefined,
    refresh: () => undefined,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, fallback?: string) =>
      typeof fallback === "string" ? fallback : key,
  }),
}));
vi.mock("@/components/providers/AuthenticationProvider", () => ({
  useAuthenticationContext: () => ({
    isAuthenticated: true,
    isAuthChecking: false,
  }),
}));
vi.mock("@/components/ui/textarea", () => ({
  Textarea: (props: React.TextareaHTMLAttributes<HTMLTextAreaElement>) => (
    <textarea {...props} />
  ),
}));
vi.mock("@/hooks/agent/useAgentVersionList", () => ({
  useAgentVersionList: () => ({ agentVersionList: [] }),
}));
vi.mock("@/hooks/agent/useAgentEditorDraft", () => ({
  useAgentEditorDraft: () => ({ isLoading: false }),
}));
vi.mock("@/hooks/agent/useAgentVersionDetail", () => ({
  useAgentVersionDetail: () => ({}),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({}),
}));
vi.mock("@/stores/agentStore", () => ({
  useAgentStore: (select: (state: { currentAgentId: number }) => unknown) =>
    select({ currentAgentId: 41 }),
}));
vi.mock("@/services/agentConfigService", () => ({ searchAgentInfo: vi.fn() }));
vi.mock(
  "../../app/[locale]/agents/[agentId]/components/agent-creation-guide",
  () => ({ AgentCreationGuide: () => null })
);
vi.mock(
  "../../app/[locale]/agents/[agentId]/components/debug/agent-debug",
  () => ({ default: () => null })
);
vi.mock("../../app/[locale]/agents/components/agent-avatar", () => ({
  default: () => null,
}));
vi.mock("../../app/[locale]/newchat/assistant-ui/nl2agent-chat-panel", () => ({
  Nl2AgentChatPanel: () => null,
}));
vi.mock("../../app/[locale]/agents/agent-version", () => ({
  default: ({
    open,
    currentVersionNo,
  }: {
    open: boolean;
    currentVersionNo?: number;
  }) =>
    open ? (
      <div>Current version: {currentVersionNo ?? "unpublished"}</div>
    ) : null,
}));
vi.mock("../../app/[locale]/agents/[agentId]/agent-config", () => ({
  default: ({
    onPublished,
    versionAction,
  }: {
    onPublished: () => void;
    versionAction: React.ReactNode;
  }) => {
    const [open, setOpen] = React.useState(false);
    return (
      <>
        {versionAction}
        <button onClick={() => setOpen(true)}>Open publish dialog</button>
        <AgentVersionPubulishModal
          open={open}
          onClose={() => setOpen(false)}
          agentId={41}
          onPublished={onPublished}
        />
      </>
    );
  },
}));
vi.mock("@/services/agentVersionService", () => ({
  publishVersion: vi.fn(),
  updateVersion: vi.fn(),
}));
function renderApp(node: React.ReactNode) {
  return render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <App>{node}</App>
    </QueryClientProvider>
  );
}

async function submitPublish(user: ReturnType<typeof userEvent.setup>) {
  const versionName = screen.getByPlaceholderText(
    "agent.version.versionNamePlaceholder"
  );
  await user.clear(versionName);
  await user.type(versionName, "v1");
  await user.click(
    screen.getByRole("button", { name: "agent.version.publish" })
  );
}

beforeEach(() => {
  vi.mocked(publishVersion).mockResolvedValue({
    success: true,
    data: {},
  } as never);
});

describe("publish navigation component contract", () => {
  it("updates the current version in version management after publishing from the editor", async () => {
    const user = userEvent.setup();
    let currentVersionNo: number | undefined;
    vi.mocked(searchAgentInfo).mockImplementation(
      async () =>
        ({
          success: true,
          data: { id: "41", current_version_no: currentVersionNo },
        }) as Awaited<ReturnType<typeof searchAgentInfo>>
    );
    vi.mocked(publishVersion).mockImplementationOnce(async () => {
      currentVersionNo = 1;
      return { success: true, data: { version_no: 1 } } as Awaited<
        ReturnType<typeof publishVersion>
      >;
    });
    renderApp(<AgentEditorPage />);

    await user.click(
      screen.getByRole("button", { name: "Open publish dialog" })
    );
    await submitPublish(user);
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
    );
    await user.click(
      screen.getByRole("button", { name: "agent.version.manage" })
    );

    expect(await screen.findByText("Current version: 1")).toBeInTheDocument();
  });

  it("UT-FE-AGUG-001 closes a successful normal publish and invokes navigation callback once", async () => {
    const user = userEvent.setup();
    const onPublished = vi.fn();
    const onClose = vi.fn();
    renderApp(
      <AgentVersionPubulishModal
        open
        onClose={onClose}
        agentId={41}
        onPublished={onPublished}
      />
    );
    await submitPublish(user);
    await waitFor(() => expect(onPublished).toHaveBeenCalledOnce());
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("UT-FE-AGUG-002 uses the same single completion callback for an A2A-capable Agent", async () => {
    const user = userEvent.setup();
    const onPublished = vi.fn();
    renderApp(
      <AgentVersionPubulishModal
        open
        onClose={vi.fn()}
        agentId={42}
        onPublished={onPublished}
      />
    );
    await submitPublish(user);
    await waitFor(() => expect(onPublished).toHaveBeenCalledOnce());
    expect(
      screen.queryByText("a2a.publishSuccessTitle")
    ).not.toBeInTheDocument();
  });

  it("UT-FE-AGUG-025 refreshes the editable Agent list after a successful publish", async () => {
    const user = userEvent.setup();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    render(
      <QueryClientProvider client={queryClient}>
        <App>
          <AgentVersionPubulishModal
            open
            onClose={vi.fn()}
            agentId={41}
            onPublished={vi.fn()}
          />
        </App>
      </QueryClientProvider>
    );

    await submitPublish(user);

    await waitFor(() =>
      expect(invalidateSpy).toHaveBeenCalledWith({
        queryKey: ["agents"],
      })
    );
  });

  it("UT-FE-AGUG-003 keeps the editor modal open and skips navigation on publish failure", async () => {
    const user = userEvent.setup();
    vi.mocked(publishVersion).mockResolvedValue({
      success: false,
      message: "failed",
    } as never);
    const onPublished = vi.fn();
    const onClose = vi.fn();
    renderApp(
      <AgentVersionPubulishModal
        open
        onClose={onClose}
        agentId={41}
        onPublished={onPublished}
      />
    );
    await submitPublish(user);
    await waitFor(() => expect(publishVersion).toHaveBeenCalledOnce());
    expect(onPublished).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});

describe("Agent publish version name default", () => {
  it("prefills an editable version name when the publish modal opens", () => {
    renderApp(
      <AgentVersionPubulishModal
        open
        onClose={vi.fn()}
        agentId={41}
        defaultVersionName="Medic 2-2609220930"
      />
    );

    expect(
      screen.getByPlaceholderText("agent.version.versionNamePlaceholder")
    ).toHaveValue("Medic 2-2609220930");
  });
});
