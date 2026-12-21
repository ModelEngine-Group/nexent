// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { MemoryRouter } from "react-router";
import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { BodyCache } from "@/lib/trajectory";
import { trajectoryService } from "@/services/trajectoryService";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import ObservabilityPage from "@/app/observability/page";
import { TrajectoryTimeline } from "@/app/observability/components/TrajectoryTimeline";
import { TrajectoryNodeDetail } from "@/app/observability/components/TrajectoryNodeDetail";
import { TrajectorySummary } from "@/app/observability/components/TrajectorySummary";
import { AgentVersion } from "@/app/observability/components/AgentVersion";
import { TrajectoryBody } from "@/app/observability/components/TrajectoryBody";
import { DirectoryFilter } from "@/app/observability/components/DirectoryFilter";
import {
  ExecutionDrawer,
  TrajectoryDrawer,
} from "@/app/observability/components/TrajectoryDrawer";
import { ObservabilityCenter } from "@/app/observability/components/ObservabilityCenter";
import { CleanupDialog } from "@/app/observability/components/CleanupDialog";
import { body, record, recordsPage, traceNode } from "./trajectoryFixtures";
import type { AuthorizationContextType } from "@/types/auth";
import { USER_ROLES } from "@/const/auth";
import type { SnapshotPage } from "@/types/trajectory";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: vi.fn(),
}));
vi.mock("@/services/tenantService", () => ({
  getTenant: vi
    .fn()
    .mockResolvedValue({ tenant_id: "tenant", tenant_name: "Tenant" }),
}));
vi.mock("@/services/trajectoryService", () => ({
  trajectoryService: {
    records: vi.fn(),
    conversation: vi.fn(),
    facets: vi.fn(),
    snapshot: vi.fn(),
    content: vi.fn(),
    cleanup: vi.fn(),
    cleanupSchedule: vi.fn(),
    saveCleanupSchedule: vi.fn(),
  },
}));
const api = vi.mocked(trajectoryService);
const auth = vi.mocked(useAuthorizationContext);
function wrapper({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <App>{children}</App>
      </MemoryRouter>
    </QueryClientProvider>
  );
}
beforeEach(() => {
  vi.clearAllMocks();
  auth.mockReturnValue({
    isAuthzReady: true,
    user: { id: "u", tenantId: "tenant", role: "SU" },
    accessibleRoutes: ["/observability"],
    canAccessRoute: (path: string) => path === "/observability",
  } as unknown as AuthorizationContextType);
  api.records.mockResolvedValue(recordsPage());
  api.conversation.mockResolvedValue({
    snapshot_id: "conversation",
    conversation_id: record.conversation_id,
    executions: [
      {
        trajectory_id: "execution",
        round_no: 1,
        turn_no: 1,
        root_agent_id: "12",
        root_agent_version_no: null,
        root_agent_version_name: null,
        business_status: "completed",
        availability: "available",
        matches_filters: true,
      },
    ],
    next_cursor: null,
    coverage: { complete: true },
    availability: "available",
    active_execution_count: 0,
  });
  api.facets.mockResolvedValue({ items: [], next_cursor: null });
});

async function openCleanup(kind: "manual" | "schedule") {
  fireEvent.click(screen.getByRole("button", { name: "trajectory.cleanup" }));
  fireEvent.click(
    await screen.findByRole("menuitem", {
      name:
        kind === "manual"
          ? "trajectory.manualCleanup"
          : "trajectory.scheduledCleanup",
    })
  );
}

describe("observability role gate", () => {
  it("allows the operations administrator to configure their own cleanup policy", async () => {
    api.cleanupSchedule.mockResolvedValue({
      tenant_id: "tenant",
      cleanup_time: "00:00",
      timezone: "Asia/Shanghai",
      enabled: true,
      retention_days: 30,
    });
    render(
      <ObservabilityCenter
        user={{ id: "admin", role: "OPS", tenantId: "tenant" } as never}
      />,
      { wrapper }
    );
    expect(
      screen.queryByRole("button", { name: "trajectory.import" })
    ).toBeNull();
    expect(
      screen.getByRole("link", { name: "trajectory.importedList" })
    ).toBeVisible();
    await openCleanup("schedule");
    expect(await screen.findByRole("spinbutton")).toHaveValue("30");
    expect(api.cleanupSchedule).toHaveBeenCalledWith(
      "tenant",
      expect.any(AbortSignal)
    );
  });
  it("allows SU to open all-tenant schedule settings without a tenant filter", async () => {
    api.cleanupSchedule.mockResolvedValue({
      tenant_id: null,
      enabled: true,
      retention_days: 30,
      cleanup_time: "00:00",
      timezone: "Asia/Shanghai",
      all_tenants: true,
      mixed: false,
      tenant_count: 2,
    });
    render(
      <ObservabilityCenter
        user={{ id: "su", role: "SU", tenantId: "tenant" } as never}
      />,
      { wrapper }
    );
    await openCleanup("schedule");
    await screen.findByRole("spinbutton");
    expect(api.cleanupSchedule).toHaveBeenCalledWith(
      undefined,
      expect.any(AbortSignal),
      true
    );
  });
  it.each(["ADMIN", "USER", "DEV", "SPEED", "ASSET_OWNER"])(
    "denies %s without fetching protected content",
    (role) => {
      auth.mockReturnValue({
        isAuthzReady: true,
        user: { id: "u", role },
        accessibleRoutes: ["/observability"],
      } as AuthorizationContextType);
      render(<ObservabilityPage />, { wrapper });
      expect(screen.getByText("trajectory.forbidden")).toBeVisible();
      expect(api.records).not.toHaveBeenCalled();
    }
  );
  it.each([
    ["OPS", ["OPS"], true],
    ["SU", ["SU"], true],
    ["ADMIN", ["ADMIN", "OPS"], true],
    ["DEV", ["DEV", "OPS"], true],
    ["SU", [], false],
    ["OPS", ["USER"], false],
    ["SU", ["SU", "OPS"], false],
  ])(
    "uses effective role arrays for page access (%s, %j)",
    async (role, roles, allowed) => {
      auth.mockReturnValue({
        isAuthzReady: true,
        user: { id: "u", tenantId: "tenant", role, roles },
        accessibleRoutes: ["/observability"],
        canAccessRoute: (path: string) => path === "/observability",
      } as unknown as AuthorizationContextType);
      const view = render(<ObservabilityPage />, { wrapper });
      if (allowed) {
        await waitFor(() => expect(api.records).toHaveBeenCalled());
        expect(
          screen.queryByText("trajectory.forbidden")
        ).not.toBeInTheDocument();
      } else {
        expect(screen.getByText("trajectory.forbidden")).toBeVisible();
        expect(api.records).not.toHaveBeenCalled();
      }
      view.unmount();
    }
  );
  it("waits for authorization and requires the server menu grant", () => {
    auth.mockReturnValue({
      isAuthzReady: false,
      user: null,
      accessibleRoutes: [],
    } as unknown as AuthorizationContextType);
    const view = render(<ObservabilityPage />, { wrapper });
    expect(api.records).not.toHaveBeenCalled();
    auth.mockReturnValue({
      isAuthzReady: true,
      user: { id: "u", role: "OPS" },
      accessibleRoutes: [],
    } as unknown as AuthorizationContextType);
    view.rerender(<ObservabilityPage />);
    expect(screen.getByText("trajectory.forbidden")).toBeVisible();
  });
});

describe("trajectory timeline", () => {
  const root = traceNode();
  const model = traceNode({
    id: "model",
    parent_id: "root",
    name: "DeepSeek",
    kind: "model",
  });
  const tool = traceNode({
    id: "tool",
    parent_id: "model",
    name: "SearchTool",
    kind: "tool",
    output: body("retention_days"),
  });
  it("marks failed nodes with only a red icon, including without timing", () => {
    const failed = { ...model, status: "failed" };
    const error = { ...tool, status: "error", duration_ms: null };
    const interrupted = {
      ...tool,
      id: "interrupted",
      name: "Interrupted tool",
      status: "interrupted",
    };
    render(
      <TrajectoryTimeline
        nodes={[root, failed, error, interrupted]}
        root={root}
        selected={failed.id}
        complete
        cache={new BodyCache()}
        onSelect={vi.fn()}
      />
    );
    const failedNode = screen.getByRole("treeitem", {
      name: /DeepSeek trajectory\.error/,
    });
    expect(failedNode.querySelector(".lucide-circle-x")).toBeVisible();
    const failedRow = failedNode.closest(".trajectory-timeline-row");
    expect(failedRow).toHaveClass("is-selected");
    expect(failedRow).not.toHaveClass("is-error");
    expect(failedRow?.querySelector(".trajectory-time-bar")).toHaveStyle({
      background: "#b29acf",
    });
    const errorNode = screen.getByRole("treeitem", {
      name: /SearchTool trajectory\.error/,
    });
    expect(errorNode.querySelector(".lucide-circle-x")).toBeVisible();
    expect(screen.getAllByText("trajectory.error")).toHaveLength(2);
  });
  it("collapses descendants with one toggle, then search retains the ancestor path", async () => {
    const user = userEvent.setup();
    render(
      <TrajectoryTimeline
        nodes={[root, model, tool]}
        root={root}
        complete
        cache={new BodyCache()}
        onSelect={vi.fn()}
      />
    );
    const collapse = screen.getByRole("button", {
      name: "trajectory.collapseAll",
    });
    expect(collapse).toHaveTextContent(/^$/);
    expect(collapse.querySelector("svg")).toBeInTheDocument();
    expect(collapse).toHaveAttribute("title", "trajectory.collapseAll");
    expect(collapse).toHaveAttribute("aria-expanded", "true");
    await user.click(collapse);
    expect(
      screen.queryByRole("treeitem", { name: /DeepSeek/ })
    ).not.toBeInTheDocument();
    const expand = screen.getByRole("button", { name: "trajectory.expandAll" });
    expect(expand).toBeVisible();
    expect(expand).toHaveTextContent(/^$/);
    expect(expand.querySelector("svg")).toBeInTheDocument();
    expect(expand).toHaveAttribute("title", "trajectory.expandAll");
    expect(expand).toHaveAttribute("aria-expanded", "false");
    await user.click(expand);
    expect(screen.getByRole("treeitem", { name: /DeepSeek/ })).toBeVisible();
    await user.click(
      screen.getByRole("button", { name: "trajectory.collapseAll" })
    );
    await user.type(
      screen.getByRole("textbox", { name: "trajectory.nodeSearch" }),
      "retention_days"
    );
    expect(screen.getByRole("treeitem", { name: /SearchTool/ })).toBeVisible();
    expect(screen.getByRole("treeitem", { name: /Root Agent/ })).toBeVisible();
  });
  it("keeps cleaned rounds in execution order and bounds mounted rows while searching", async () => {
    const nodes = [
      traceNode({ round_no: 1 }),
      ...Array.from({ length: 500 }, (_, index) =>
        traceNode({
          id: `node-${index}`,
          parent_id: "root",
          name: `Call-${index}`,
          round_no: 1,
        })
      ),
      traceNode({ id: "round-3", name: "Third round", round_no: 3 }),
    ];
    const view = render(
      <TrajectoryTimeline
        nodes={nodes}
        complete
        cache={new BodyCache()}
        onSelect={vi.fn()}
        unavailable={[
          {
            trajectory_id: "missing-2",
            round_no: 2,
            turn_no: 2,
            availability: "expired",
            root_agent_id: "7",
            root_agent_version_no: null,
            root_agent_version_name: null,
            business_status: "completed",
            matches_filters: false,
          },
        ]}
      />
    );
    expect(screen.getAllByRole("treeitem").length).toBeLessThan(50);
    const container = view.container.querySelector(".trajectory-timeline")!;
    fireEvent.scroll(container, { target: { scrollTop: 22000 } });
    expect(
      screen.getByText("trajectory.availability.expired")
    ).toBeInTheDocument();
    const rendered = [
      ...view.container.querySelectorAll(".trajectory-timeline-row"),
    ];
    const expired = rendered.findIndex((entry) =>
      entry.textContent?.includes("trajectory.availability.expired")
    );
    expect(rendered[expired + 1]).toHaveTextContent("Third round");
    await userEvent.type(
      screen.getByRole("textbox", { name: "trajectory.nodeSearch" }),
      "Call-499"
    );
    expect(screen.getByRole("treeitem", { name: /Call-499/ })).toBeVisible();
    expect(screen.getByRole("treeitem", { name: /Root Agent/ })).toBeVisible();
    expect(
      screen.queryByText("trajectory.availability.expired")
    ).not.toBeInTheDocument();
  });
  it("keeps parallel spans on the shared root time scale", () => {
    const a = traceNode({
      id: "a",
      parent_id: "root",
      started_at: "2026-11-10T01:00:00.500Z",
      duration_ms: 500,
    });
    const b = traceNode({
      id: "b",
      parent_id: "root",
      started_at: a.started_at,
      duration_ms: 1000,
    });
    const view = render(
      <TrajectoryTimeline
        nodes={[root, a, b]}
        root={root}
        complete
        cache={new BodyCache()}
        onSelect={vi.fn()}
      />
    );
    const bars = view.container.querySelectorAll(".trajectory-time-bar");
    expect(bars[1]).toHaveStyle({ left: "25%", width: "25%" });
    expect(bars[2]).toHaveStyle({ left: "25%", width: "50%" });
    expect(
      view.container.querySelectorAll(".trajectory-range-guide")
    ).toHaveLength(2);
  });
});

describe("node details and bounded body reads", () => {
  it.each([undefined, -1, Number.NaN, 0.5])(
    "keeps invalid version %s unknown",
    (version) => {
      render(<AgentVersion version={version} name="Untrusted label" />);
      expect(screen.getByText("trajectory.unknownVersion")).toBeVisible();
      expect(screen.queryByTitle("Untrusted label")).not.toBeInTheDocument();
    }
  );
  it.each([
    [3, "V3"],
    [0, "trajectory.draftVersion"],
    [null, "trajectory.unknownVersion"],
  ])("shows the selected Agent version %s", (version, label) => {
    const props = {
      conversationId: "1",
      cache: new BodyCache(),
      onParent: vi.fn(),
      onLoaded: vi.fn(),
    };
    const view = render(
      <TrajectoryNodeDetail
        {...props}
        node={traceNode({ agent_version_no: version as number | null })}
      />,
      { wrapper }
    );
    expect(screen.getByText(String(label))).toBeVisible();
    view.rerender(
      <TrajectoryNodeDetail
        {...props}
        node={traceNode({ id: "model", kind: "model", agent_version_no: 99 })}
      />
    );
    expect(screen.queryByText("V99")).not.toBeInTheDocument();
    expect(
      screen.queryByText("trajectory.agentVersion")
    ).not.toBeInTheDocument();
  });
  it("shows each Agent version in the tree without assigning one to tools", () => {
    render(
      <TrajectoryTimeline
        nodes={[
          traceNode({ agent_version_no: 3 }),
          traceNode({
            id: "sub",
            parent_id: "root",
            name: "Child",
            agent_version_no: 2,
          }),
          traceNode({
            id: "tool",
            parent_id: "root",
            kind: "tool",
            name: "Tool",
            agent_version_no: 99,
          }),
        ]}
        complete
        cache={new BodyCache()}
        onSelect={vi.fn()}
      />
    );
    expect(
      screen.getByRole("treeitem", { name: /Root Agent.*V3/ })
    ).toBeVisible();
    expect(screen.getByRole("treeitem", { name: /Child.*V2/ })).toBeVisible();
    expect(screen.queryByText("V99")).not.toBeInTheDocument();
  });
  it.each(["agent", "tool"])(
    "does not show model-only metrics on %s",
    (kind) => {
      render(
        <TrajectoryNodeDetail
          node={traceNode({ kind })}
          conversationId="1"
          cache={new BodyCache()}
          onParent={vi.fn()}
          onLoaded={vi.fn()}
        />,
        { wrapper }
      );
      expect(screen.queryByText("trajectory.ttft")).not.toBeInTheDocument();
      expect(
        screen.queryByText("trajectory.throughput")
      ).not.toBeInTheDocument();
      expect(screen.getByText(/trajectory.finished/)).toHaveTextContent(
        "2026-11-10 09:00:02"
      );
    }
  );
  it("shows valid model zero TTFT and unknown throughput separately", () => {
    render(
      <TrajectoryNodeDetail
        node={traceNode({ kind: "model", ttft_ms: 0, throughput: null })}
        conversationId="1"
        cache={new BodyCache()}
        onParent={vi.fn()}
        onLoaded={vi.fn()}
      />,
      { wrapper }
    );
    expect(screen.getByText("0 ms")).toBeVisible();
    expect(screen.getByText("— Token/s")).toBeVisible();
    expect(screen.queryByText("trajectory.modelCalls")).not.toBeInTheDocument();
  });
  it.each(['{"content":{}}', "{}", ""])(
    "waits for the first body chunk instead of flashing preview %j",
    async (preview) => {
      let resolve!: (value: Awaited<ReturnType<typeof api.content>>) => void;
      api.content.mockImplementationOnce(
        () =>
          new Promise((done) => {
            resolve = done;
          })
      );
      const view = render(
        <TrajectoryBody
          reference={{ ...body(preview, false), text: null, preview }}
          slot="input"
          conversationId="1"
          nodeId="model"
          cache={new BodyCache()}
          onLoaded={vi.fn()}
        />,
        { wrapper }
      );
      expect(view.container.querySelector("pre code")).toBeNull();
      expect(screen.getByRole("status")).toHaveTextContent(
        "trajectory.loadingContent"
      );
      expect(
        screen.queryByRole("button", { name: "trajectory.copy" })
      ).not.toBeInTheDocument();
      const text = JSON.stringify({
        max_tokens: 1024,
        messages: [{ role: "user", content: "你好" }],
      });
      await waitFor(() => expect(api.content).toHaveBeenCalledOnce());
      await act(async () =>
        resolve({
          text,
          offset: 0,
          next_offset: new TextEncoder().encode(text).length,
          byte_count: new TextEncoder().encode(text).length,
          char_count: Array.from(text).length,
          complete: true,
          offset_unit: "utf8_bytes",
        })
      );
      expect(view.container.querySelector("pre code")?.textContent).toBe(
        JSON.stringify(JSON.parse(text), null, 2)
      );
      expect(screen.queryByRole("status")).not.toBeInTheDocument();
      expect(
        screen.getByRole("button", { name: "trajectory.copy" })
      ).toBeEnabled();
      expect(api.content).toHaveBeenCalledTimes(1);
    }
  );
  it("keeps failed initial previews hidden and displays the body after retry", async () => {
    api.content.mockRejectedValueOnce({ code: "storage_busy" });
    const view = render(
      <TrajectoryBody
        reference={body('{"content":{}}', false)}
        slot="input"
        conversationId="1"
        nodeId="model"
        cache={new BodyCache()}
        onLoaded={vi.fn()}
      />,
      { wrapper }
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "trajectory.errors.storage_busy"
    );
    expect(view.container.querySelector("pre code")).toBeNull();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    const text = JSON.stringify({ max_tokens: 2048 });
    api.content.mockResolvedValueOnce({
      text,
      offset: 0,
      next_offset: text.length,
      byte_count: text.length,
      char_count: text.length,
      complete: true,
      offset_unit: "utf8_bytes",
    });
    fireEvent.click(screen.getByRole("button", { name: "trajectory.retry" }));
    await waitFor(() =>
      expect(view.container.querySelector("pre code")?.textContent).toBe(
        JSON.stringify({ max_tokens: 2048 }, null, 2)
      )
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
  it("automatically loads the first UTF-8 chunk, appends on scroll, and aborts on unmount", async () => {
    api.content.mockResolvedValueOnce({
      text: "中文",
      offset: 0,
      next_offset: 6,
      complete: false,
      byte_count: 12,
      char_count: 4,
      offset_unit: "utf8_bytes",
    });
    let resolve!: (value: Awaited<ReturnType<typeof api.content>>) => void;
    api.content.mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        })
    );
    const cache = new BodyCache();
    const view = render(
      <TrajectoryBody
        reference={body("预览", false)}
        slot="input"
        conversationId="1"
        nodeId="n"
        cache={cache}
        onLoaded={vi.fn()}
      />,
      { wrapper }
    );
    await waitFor(() =>
      expect(view.container.querySelector("pre code")?.textContent).toBe(
        JSON.stringify({ content: "中文" }, null, 2)
      )
    );
    expect(api.content).toHaveBeenCalledTimes(1);
    expect(
      screen.queryByRole("button", { name: "trajectory.nextChunk" })
    ).not.toBeInTheDocument();
    const content = view.container.querySelector("pre")!;
    fireEvent.scroll(content, { target: { scrollTop: 20 } });
    expect(api.content.mock.calls[1][2]).toBe(6);
    expect(view.container.querySelector("pre code")?.textContent).toBe(
      JSON.stringify({ content: "中文" }, null, 2)
    );
    const signal = api.content.mock.calls[1][3]!;
    view.unmount();
    expect(signal.aborted).toBe(true);
    await act(async () =>
      resolve({
        text: "后续",
        offset: 6,
        next_offset: 12,
        complete: true,
        byte_count: 12,
        char_count: 4,
        offset_unit: "utf8_bytes",
      })
    );
    expect(cache.bytes).toBeLessThanOrEqual(32 * 1024 * 1024);
  });
  it("reports missing reasoning without invoking a model", () => {
    render(
      <TrajectoryBody
        reference={{ ...body(), availability: "not_returned", text: null }}
        slot="reasoning"
        conversationId="1"
        nodeId="n"
        cache={new BodyCache()}
        onLoaded={vi.fn()}
      />,
      { wrapper }
    );
    expect(
      screen.getByText("trajectory.bodyAvailability.not_returned")
    ).toBeVisible();
    expect(api.content).not.toHaveBeenCalled();
  });
});

describe("summary, facets and drawer", () => {
  it("does not invent zero samples before a complete server summary exists", () => {
    render(<TrajectorySummary />);
    expect(screen.getAllByText("trajectory.samplesUnknown")).toHaveLength(3);
  });
  it("uses server summary rather than rows on the current page", () => {
    const { summary } = recordsPage();
    render(<TrajectorySummary summary={summary} />);
    expect(screen.getByText("30")).toBeVisible();
    expect(screen.getByText("3")).toBeVisible();
  });
  it("debounces remote option search and supports loading the next page", async () => {
    api.facets
      .mockResolvedValueOnce({
        items: [{ id: "1", name: "Owner", tenant_id: "t" }],
        next_cursor: "more",
      })
      .mockResolvedValue({ items: [], next_cursor: null });
    const onChange = vi.fn();
    render(
      <DirectoryFilter
        facet="users"
        filters={{ tenant_id: "t" }}
        onChange={onChange}
      />,
      { wrapper }
    );
    fireEvent.mouseDown(screen.getByRole("combobox"));
    await waitFor(() => expect(screen.getByText("Owner")).toBeVisible(), {
      timeout: 5000,
    });
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.loadMore" })
    );
    await waitFor(() =>
      expect(api.facets.mock.calls.some((call) => call[3] === "more")).toBe(
        true
      )
    );
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "Other" },
    });
    expect(
      api.facets.mock.calls.filter((call) => call[2] === "Other")
    ).toHaveLength(0);
    await waitFor(() =>
      expect(api.facets.mock.calls.some((call) => call[2] === "Other")).toBe(
        true
      )
    );
  });
  it("fetches a specific execution, closes via mask, and aborts pending segment on unmount", async () => {
    api.snapshot.mockResolvedValue({
      snapshot_id: "snap",
      conversation_id: record.conversation_id,
      trajectory_id: "execution",
      root_node_id: "root",
      nodes: [traceNode()],
      context_nodes: [],
      next_cursor: "next",
      coverage: { complete: true },
      scope: {
        kind: "execution",
        complete: false,
        aggregates: "execution_subtree",
      },
    });
    const close = vi.fn();
    const view = render(<TrajectoryDrawer row={record} onClose={close} />, {
      wrapper,
    });
    expect(await screen.findByRole("treeitem")).toBeVisible();
    expect(
      document.querySelector(".trajectory-drawer-heading")
    ).not.toBeInTheDocument();
    expect(api.snapshot.mock.calls[0][0].trajectory_id).toBe("execution");
    fireEvent.click(document.querySelector(".ant-drawer-mask")!);
    expect(close).toHaveBeenCalledOnce();
    api.snapshot.mockImplementationOnce(
      () => new Promise<SnapshotPage>(() => {})
    );
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.loadMore" })
    );
    await waitFor(() => expect(api.snapshot).toHaveBeenCalledTimes(2));
    expect(api.snapshot.mock.calls[1][1]).toEqual({
      cursor: "next",
      snapshot_id: "snap",
    });
    const signal = api.snapshot.mock.calls[1][2]!;
    view.unmount();
    expect(signal.aborted).toBe(true);
  });
  it("marks a deleted root agent in the drawer heading without losing its name", async () => {
    api.snapshot.mockResolvedValue({
      snapshot_id: "snap",
      conversation_id: record.conversation_id,
      trajectory_id: "execution",
      root_node_id: "root",
      nodes: [traceNode()],
      context_nodes: [],
      next_cursor: null,
      coverage: { complete: true },
      scope: {
        kind: "execution",
        complete: true,
        aggregates: "execution_subtree",
      },
    });
    render(
      <TrajectoryDrawer
        row={{
          ...record,
          root_agent_name: "Removed Agent",
          root_agent_deleted: true,
        }}
        onClose={vi.fn()}
      />,
      { wrapper }
    );

    const heading = await screen.findByRole("heading", { level: 1 });
    expect(heading).toHaveTextContent("Removed Agent");
    expect(heading).toHaveTextContent("common.deletedAgentSuffix");
  });

  it("never requests a snapshot for an expired placeholder row", async () => {
    api.conversation.mockResolvedValueOnce({
      snapshot_id: "conversation",
      conversation_id: record.conversation_id,
      executions: [],
      next_cursor: null,
      coverage: { complete: false },
      availability: "expired",
      active_execution_count: 0,
    });
    render(
      <TrajectoryDrawer
        row={{ ...record, trajectory_id: null, availability: "expired" }}
        onClose={vi.fn()}
      />,
      { wrapper }
    );
    expect(
      await screen.findByText("trajectory.availability.expired")
    ).toBeVisible();
    expect(api.snapshot).not.toHaveBeenCalled();
  });
  it("drops the viewer and cached bodies when a content reference is invalidated", async () => {
    api.snapshot.mockResolvedValue({
      snapshot_id: "snap",
      conversation_id: record.conversation_id,
      trajectory_id: "execution",
      root_node_id: "root",
      nodes: [traceNode({ input: body("private preview", false) })],
      context_nodes: [],
      next_cursor: null,
      coverage: { complete: true },
      scope: {
        kind: "execution",
        complete: true,
        aggregates: "execution_subtree",
      },
    });
    api.content.mockRejectedValueOnce(
      Object.assign(new Error(), { code: "snapshot_reset" })
    );
    render(<TrajectoryDrawer row={record} onClose={vi.fn()} />, { wrapper });
    await waitFor(() =>
      expect(screen.queryByText("private preview")).not.toBeInTheDocument()
    );
    expect(
      await screen.findByText("trajectory.errors.snapshot_reset")
    ).toBeVisible();
    expect(screen.queryByRole("treeitem")).not.toBeInTheDocument();
  });
});

describe("administrator page and cleanup confirmation", () => {
  const admin = {
    id: "admin",
    email: "admin@example.test",
    role: USER_ROLES.OPS,
    tenantId: "tenant",
  };
  it.each([1, 2])(
    "opens the chat link only for the authorized reply revision %s",
    async (revision) => {
      const result = recordsPage();
      result.items[0] = {
        ...record,
        conversation_id: "42",
        matched_replies: [
          {
            source: {
              conversation_id: 42,
              assistant_message_id: 101,
              reply_revision: 1,
              feedback_revision: 5,
            },
            question_preview: "old question",
            answer_preview: "old answer",
            has_comment: false,
            opinion_flag: null,
            root_agent_id: "12",
            started_at: "2026-11-10T01:00:00Z",
            execution_count: 1,
          },
        ],
      };
      api.records.mockResolvedValue(result);
      api.conversation.mockReturnValueOnce(new Promise(() => {}));
      const initial = window.location.href;
      try {
        window.history.replaceState(
          {},
          "",
          "?conversation_id=42&assistant_message_id=101&reply_revision=" +
            revision
        );
        render(<ObservabilityCenter user={admin} />, { wrapper });
        await screen.findByText(
          "Conversation",
          { selector: ".trajectory-record-agent > span" },
          { timeout: 5000 }
        );
        if (revision === 1)
          await waitFor(() => expect(api.conversation).toHaveBeenCalledOnce());
        else expect(api.conversation).not.toHaveBeenCalled();
      } finally {
        window.history.replaceState({}, "", initial);
        api.conversation.mockReset();
      }
    }
  );
  it("shows the historical root version in the execution list", async () => {
    const result = recordsPage();
    result.items[0] = { ...record, root_agent_version_no: 3 };
    api.records.mockResolvedValue(result);
    render(<ObservabilityCenter user={admin} />, { wrapper });
    expect(await screen.findByText("V3")).toBeVisible();
  });
  it("keeps the statistics status mounted while loading the next page", async () => {
    const firstPage = recordsPage();
    firstPage.summary.scope_type = "tenant";
    firstPage.summary.computed_at = "2026-11-13T00:00:00Z";
    let resolveNextPage!: (page: ReturnType<typeof recordsPage>) => void;
    const nextPage = new Promise<ReturnType<typeof recordsPage>>((resolve) => {
      resolveNextPage = resolve;
    });
    api.records.mockResolvedValueOnce(firstPage).mockReturnValueOnce(nextPage);

    render(<ObservabilityCenter user={admin} />, { wrapper });
    const status = (
      await screen.findByText("trajectory.statisticsComputedAt")
    ).closest('[role="status"]');

    fireEvent.click(within(screen.getByTitle("2")).getByText("2"));

    expect(
      await screen.findByText("trajectory.statisticsPreparing")
    ).toBeVisible();
    expect(status).toHaveAttribute("aria-busy", "true");
    expect(status).toHaveTextContent("trajectory.statisticsPreparing");
    expect(api.records.mock.calls[1][0]).toMatchObject({ page: 2 });

    await act(async () => resolveNextPage({ ...firstPage, page: 2 }));
    await waitFor(() => {
      expect(status).toHaveAttribute("aria-busy", "false");
      expect(status).toHaveTextContent("trajectory.statisticsComputedAt");
    });
  });
  it("opens with the authenticated tenant and queries on explicit ID submit", async () => {
    render(<ObservabilityCenter user={admin} />, { wrapper });
    await waitFor(() => expect(api.records).toHaveBeenCalledOnce());
    expect(api.records.mock.calls[0][0]).toMatchObject({
      tenant_id: "tenant",
      page: 1,
      page_size: 10,
    });
    await userEvent.type(
      screen.getByRole("combobox", { name: "trajectory.conversationSearch" }),
      "9223372036854775806"
    );
    expect(api.records).toHaveBeenCalledOnce();
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.query" })
    );
    await waitFor(() => expect(api.records).toHaveBeenCalledTimes(2));
    expect(api.records.mock.calls[1][0].conversation_query).toBe(
      "9223372036854775806"
    );
    expect(api.records.mock.calls[1][0]).not.toHaveProperty("query_id");
  });
  it("separates title matches from picking a single conversation and resets both via the active tag", async () => {
    api.facets.mockResolvedValue({
      items: [{ id: "42", name: "月报复核", tenant_id: "tenant" }],
      next_cursor: null,
    });
    const { container } = render(<ObservabilityCenter user={admin} />, {
      wrapper,
    });
    const search = screen.getByRole("combobox", {
      name: "trajectory.conversationSearch",
    });
    const query = () => api.records.mock.calls.at(-1)?.[0];
    await userEvent.type(search, "月报");
    await screen.findByText("ID 42");
    expect(api.records).toHaveBeenCalledTimes(1);
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(query()?.conversation_query).toBe("月报"));
    expect(query()?.conversation_id).toBeUndefined();
    await userEvent.click(search);
    await userEvent.click(await screen.findByText("ID 42"));
    await waitFor(() => expect(query()?.conversation_id).toBe("42"));
    expect(query()?.conversation_query).toBeUndefined();
    expect(search).toHaveValue("月报复核");
    await userEvent.click(
      container.querySelector<HTMLElement>(
        ".trajectory-active-filters .ant-tag-close-icon"
      )!
    );
    await waitFor(() => expect(query()?.conversation_id).toBeUndefined());
    expect(search).toHaveValue("");
    expect(
      screen.queryByRole("button", { name: "trajectory.clear" })
    ).toBeNull();
  });
  it("keeps draft version, no feedback and no comment visible while collapsed without requerying", async () => {
    const page = recordsPage();
    page.agent_version_options = [0, 1];
    api.records.mockResolvedValue(page);
    const initial = window.location.href;
    try {
      window.history.replaceState({}, "", "?agent_id=7&agent_version_no=0");
      const { container } = render(<ObservabilityCenter user={admin} />, {
        wrapper,
      });
      const panel = within(
        container.querySelector<HTMLElement>(".trajectory-filters")!
      );
      expect(panel.getAllByRole("combobox")).toHaveLength(3);
      expect(panel.getByText("trajectory.draftVersion")).toBeVisible();
      await userEvent.click(
        panel.getByRole("button", { name: /trajectory.moreFilters/ })
      );
      for (const [label, option] of [
        ["opinion", "noneFeedback"],
        ["comment", "noComment"],
      ]) {
        fireEvent.mouseDown(
          panel.getByRole("combobox", { name: "evolution." + label })
        );
        await userEvent.click(
          await screen.findByText("evolution." + option, {
            selector: ".ant-select-item-option-content",
          })
        );
      }
      await waitFor(() =>
        expect(api.records.mock.calls.at(-1)?.[0]).toMatchObject({
          opinion: "none",
          has_comment: false,
          agent_version_no: 0,
        })
      );
      const sent = api.records.mock.calls.length;
      await userEvent.click(
        panel.getByRole("button", { name: /trajectory.lessFilters/ })
      );
      expect(panel.getAllByRole("combobox")).toHaveLength(3);
      expect(
        panel.getByRole("button", { name: /trajectory.moreFilters/ })
      ).toHaveTextContent("3");
      expect(
        panel.getByText(/evolution.comment: evolution.noComment/)
      ).toBeVisible();
      expect(
        panel.getByText(/evolution.opinion: evolution.noneFeedback/)
      ).toBeVisible();
      expect(api.records).toHaveBeenCalledTimes(sent);
    } finally {
      window.history.replaceState({}, "", initial);
    }
  });
  it("clears lower selectors and pending keyword when a user changes", async () => {
    api.facets.mockImplementation(async (facet) => ({
      items: [
        {
          id: facet === "users" ? "new-owner" : "12",
          name: facet === "users" ? "New Owner" : "Historical Agent",
          tenant_id: "tenant",
        },
      ],
      next_cursor: null,
    }));
    render(<ObservabilityCenter user={admin} />, { wrapper });
    await userEvent.type(
      screen.getByRole("combobox", { name: "trajectory.conversationSearch" }),
      "old draft"
    );
    fireEvent.mouseDown(
      screen.getByRole("combobox", { name: "trajectory.users" })
    );
    await waitFor(() => expect(screen.getByText("New Owner")).toBeVisible(), {
      timeout: 5000,
    });
    await userEvent.click(screen.getByText("New Owner"));
    await waitFor(() =>
      expect(api.records.mock.calls.at(-1)?.[0].target_user_id).toBe(
        "new-owner"
      )
    );
    expect(
      screen.getByRole("combobox", { name: "trajectory.conversationSearch" })
    ).toHaveValue("");
    expect(api.records.mock.calls.at(-1)?.[0].conversation_id).toBeUndefined();
  });
  it("requires SU to choose a tenant in the manual cleanup dialog and keeps every batch scoped", async () => {
    api.facets.mockResolvedValue({
      items: [{ id: "other", tenant_id: "other", name: "Other Tenant" }],
      next_cursor: null,
    });
    const result = {
      cutoff_at: "2026-11-03T00:00:00Z",
      scanned_runs: 1,
      deleted_runs: 1,
      deleted_bytes: 10,
      skipped_active: 0,
      pending_runs: 0,
      failed_runs: 0,
    };
    api.cleanup
      .mockResolvedValueOnce({ ...result, done: false, next_cursor: "next" })
      .mockResolvedValueOnce({ ...result, done: true, next_cursor: null });
    render(<ObservabilityCenter user={{ ...admin, role: USER_ROLES.SU }} />, {
      wrapper,
    });
    await openCleanup("manual");
    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).getByRole("button", { name: "trajectory.confirmCleanup" })
    ).toBeDisabled();
    expect(api.cleanup).not.toHaveBeenCalled();
    fireEvent.mouseDown(
      within(dialog).getByRole("combobox", { name: "trajectory.tenants" })
    );
    fireEvent.click(await screen.findByText("Other Tenant"));
    fireEvent.click(
      within(dialog).getByRole("button", { name: "trajectory.confirmCleanup" })
    );
    await waitFor(() => expect(api.cleanup).toHaveBeenCalledTimes(2));
    expect(api.cleanup.mock.calls.map((call) => call[3])).toEqual([
      "other",
      "other",
    ]);
    expect(api.cleanup.mock.calls[1][1]).toBe("next");
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
  });
  it.each(["0", "366", ""])(
    "blocks manual cleanup for invalid %s days",
    (value) => {
      render(<CleanupDialog onClose={vi.fn()} onComplete={vi.fn()} />, {
        wrapper,
      });
      fireEvent.change(screen.getByRole("spinbutton"), { target: { value } });
      expect(
        screen.getByRole("button", { name: "trajectory.confirmCleanup" })
      ).toBeDisabled();
      expect(api.cleanup).not.toHaveBeenCalled();
    }
  );
  it.each([0, 3])(
    "closes after all batches finish with %s deletions and refreshes the list",
    async (deleted) => {
      const result = {
        cutoff_at: "2026-11-03T01:00:00Z",
        scanned_runs: deleted,
        deleted_runs: deleted,
        deleted_bytes: deleted * 100,
        skipped_active: 0,
        pending_runs: 0,
        failed_runs: 0,
        done: true,
        next_cursor: null,
      };
      let finish!: (value: typeof result) => void;
      api.cleanup
        .mockResolvedValueOnce({ ...result, done: false, next_cursor: "next" })
        .mockImplementationOnce(
          () =>
            new Promise((resolve) => {
              finish = resolve;
            })
        );
      render(<ObservabilityCenter user={admin} />, { wrapper });
      await waitFor(() => expect(api.records).toHaveBeenCalledOnce());
      await openCleanup("manual");
      const dialog = await screen.findByRole("dialog");
      fireEvent.click(
        within(dialog).getByRole("button", {
          name: "trajectory.confirmCleanup",
        })
      );
      await waitFor(() => expect(api.cleanup).toHaveBeenCalledTimes(2));
      expect(dialog).toBeVisible();
      expect(
        within(dialog).queryByRole("button", { name: "trajectory.stopCleanup" })
      ).not.toBeInTheDocument();
      expect(
        within(dialog).queryByRole("button", { name: "trajectory.close" })
      ).not.toBeInTheDocument();
      fireEvent.keyDown(dialog, { key: "Escape", code: "Escape", keyCode: 27 });
      expect(dialog).toBeVisible();
      expect(api.cleanup.mock.calls[1][2]?.aborted).toBe(false);
      expect(
        within(dialog).getByRole("button", {
          name: "trajectory.confirmCleanup",
        })
      ).toBeDisabled();
      expect(api.records).toHaveBeenCalledOnce();
      await act(async () => finish(result));
      await waitFor(() =>
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
      );
      await waitFor(() => expect(api.records).toHaveBeenCalledTimes(2));
    }
  );
  it("keeps the dialog open after a request error and closes after a successful retry", async () => {
    api.cleanup
      .mockRejectedValueOnce({ code: "storage_busy" })
      .mockResolvedValueOnce({
        cutoff_at: "2026-11-03T01:00:00Z",
        scanned_runs: 0,
        deleted_runs: 0,
        deleted_bytes: 0,
        skipped_active: 0,
        pending_runs: 0,
        failed_runs: 0,
        done: true,
        next_cursor: null,
      });
    const onClose = vi.fn();
    render(<CleanupDialog onClose={onClose} onComplete={vi.fn()} />, {
      wrapper,
    });
    fireEvent.click(
      screen.getByRole("button", { name: "trajectory.confirmCleanup" })
    );
    await waitFor(() =>
      expect(screen.getByText("trajectory.errors.storage_busy")).toBeVisible()
    );
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getAllByRole("button", { name: "trajectory.retry" })[0]
    );
    await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  });
  it.each([1, 365])("confirms %s days with pending runs", async (value) => {
    api.cleanup.mockResolvedValue({
      cutoff_at: "2026-11-03T01:00:00Z",
      scanned_runs: 5,
      deleted_runs: 3,
      deleted_bytes: 400,
      skipped_active: 1,
      pending_runs: 1,
      failed_runs: 1,
      done: true,
      next_cursor: null,
    });
    const complete = vi.fn();
    const onClose = vi.fn();
    render(<CleanupDialog onClose={onClose} onComplete={complete} />, {
      wrapper,
    });
    expect(api.cleanup).not.toHaveBeenCalled();
    const days = screen.getByRole("spinbutton", {
      name: "trajectory.beforeDays",
    });
    await userEvent.clear(days);
    expect(
      screen.getByRole("button", { name: "trajectory.confirmCleanup" })
    ).toBeDisabled();
    await userEvent.type(days, String(value));
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.confirmCleanup" })
    );
    expect(await screen.findByText("trajectory.cleanupPartial")).toBeVisible();
    expect(
      screen.queryByText("trajectory.cleanupDone")
    ).not.toBeInTheDocument();
    expect(api.cleanup.mock.calls[0][0]).toBe(value);
    expect(complete).toHaveBeenCalledOnce();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getAllByRole("button", { name: "trajectory.close" }).at(-1)!
    );
    expect(onClose).toHaveBeenCalledOnce();
  });
});

describe("original execution evidence", () => {
  const reference = {
    conversation_id: 61,
    trajectory_id: "segment",
    node_id: "node",
    trace_id: "trace",
    span_id: "span",
  };
  it.each([
    "content_expired",
    "trajectory_not_captured",
    "administrator_required",
  ])("reports %s without falling back to another execution", async (code) => {
    api.snapshot.mockRejectedValueOnce({ code });
    render(<ExecutionDrawer reference={reference} onClose={vi.fn()} />, {
      wrapper,
    });
    expect(await screen.findByText("trajectory.errors." + code)).toBeVisible();
    expect(api.conversation).not.toHaveBeenCalled();
  });
  it.each(["span", "other"])(
    "checks a reported span before rendering the original node (%s)",
    async (span_id) => {
      api.snapshot.mockResolvedValueOnce({
        snapshot_id: "snap",
        conversation_id: "61",
        trajectory_id: "segment",
        root_node_id: "node",
        context_nodes: [],
        next_cursor: null,
        coverage: { complete: true },
        scope: {
          kind: "execution",
          complete: true,
          aggregates: "execution_subtree",
        },
        nodes: [
          traceNode({
            id: "node",
            name: "Original",
            source: { trace_id: "trace", span_id, export_seq: "1" },
            truncated: ["output"],
          }),
        ],
      });
      render(<ExecutionDrawer reference={reference} onClose={vi.fn()} />, {
        wrapper,
      });
      if (span_id === "span") {
        expect(
          await screen.findByText("evolution.truncatedEvidence")
        ).toBeVisible();
        expect(screen.getByRole("treeitem")).toHaveAttribute(
          "aria-selected",
          "true"
        );
      } else {
        expect(
          await screen.findByText("trajectory.errors.step_mismatch")
        ).toBeVisible();
        expect(screen.queryByText("Original")).toBeNull();
      }
      expect(api.snapshot).toHaveBeenCalledWith(
        expect.objectContaining({
          conversation_id: "61",
          trajectory_id: "segment",
        }),
        { node_id: "node" },
        expect.any(AbortSignal)
      );
      expect(api.conversation).not.toHaveBeenCalled();
    }
  );
});
