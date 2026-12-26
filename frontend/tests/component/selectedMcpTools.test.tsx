// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { App } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Tool, ToolParam } from "@/types/agentConfig";
import ToolManagement from "@/app/agents/[agentId]/components/capability/ToolManagement";
import { render } from "./resourceDrawerTestUtils";

const state = vi.hoisted(() => ({
  agentId: 42,
  editedAgent: { tools: [] as Tool[] },
  catalog: [] as Tool[],
  readOnly: false,
  merge: vi.fn<(tool: Tool) => Promise<ToolParam[] | null>>(),
  updateTools: vi.fn(),
}));

vi.mock("@/stores/agentStore", () => ({
  useAgentStore: Object.assign(
    (select: (value: typeof state) => unknown) => select(state),
    { getState: () => state }
  ),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    i18n: { language: "en" },
    t: (
      key: string,
      options?: { name?: string; selected?: number; total?: number }
    ) => {
      if (key === "toolPool.mcpSelectedToolCount" && options) {
        return `${options.selected}/${options.total} tools`;
      }
      return options?.name ? `${key} ${options.name}` : key;
    },
  }),
}));
vi.mock("@/hooks/agent/useToolList", () => ({
  useToolList: () => ({
    availableTools: state.catalog,
    // As in the real hook: a tool the user may not add is left out here but
    // stays in `availableTools`, so a selected one can be shown and removed.
    selectableTools: state.catalog.filter(
      (tool) =>
        tool.is_user_selectable !== false &&
        !tool.blocked_by_denylist &&
        !tool.mcp_grant_missing
    ),
  }),
}));
vi.mock("@/hooks/agent/useAgentReadOnly", () => ({
  useAgentReadOnly: () => state.readOnly,
}));
vi.mock("@/hooks/mcp/useMcpServerList", () => ({
  useMcpServerList: () => ({ serverList: [] }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { tenantId: "tenant" } }),
}));
vi.mock("@/hooks/useConfig", () => ({
  useConfig: () => ({
    isImageUnderstandingAvailable: true,
    isVideoUnderstandingAvailable: true,
    isAudioUnderstandingAvailable: true,
    isEmbeddingAvailable: true,
  }),
}));
vi.mock("@/hooks/useKnowledgeBaseSelector", () => ({
  usePrefetchKnowledgeBases: () => ({ prefetchKnowledgeBases: vi.fn() }),
}));
vi.mock(
  "@/app/agents/[agentId]/components/capability/tool/useMergedToolParams",
  () => ({ useMergedToolParams: () => state.merge })
);
vi.mock("@/app/agents/components/capability/tool/ToolConfigModal", () => ({
  default: ({ tool }: { tool: Tool }) => <div>Configure {tool.name}</div>,
}));

const tool = (id: string, name: string, usage?: string): Tool => ({
  id,
  name,
  source: "mcp",
  usage,
  initParams: [],
  description: `Details for ${name}`,
});
const line = tool("1", "line", "vis");
const pie = tool("2", "pie", "vis");
const bars = tool("3", "bars", "vis");
const other = tool("4", "calendar", "calendar");
const local = { ...tool("5", "local"), source: "local" };
const unknown = tool("6", "legacy");

const renderManagement = () =>
  render(
    <App>
      <ToolManagement currentAgentId={42} highFidelity />
    </App>
  );

function openService() {
  fireEvent.click(
    screen.getByRole("button", { name: "toolPool.mcpSelectService vis" })
  );
  return screen.getByRole("dialog", { name: "toolPool.mcpSelectService vis" });
}

describe("selected MCP tools", () => {
  beforeEach(() => {
    state.agentId = 42;
    state.catalog = [line, pie, bars, other, local];
    state.editedAgent.tools = [line, pie, other, local, unknown];
    state.readOnly = false;
    state.merge
      .mockReset()
      .mockImplementation(async (entry) => entry.initParams);
  });

  it("keeps a version-only entry for a previously bound MCP tool outside the picker", () => {
    state.catalog = [line, pie, bars].map(tool => ({ ...tool, is_user_selectable: false }));
    state.editedAgent.tools = [line, { ...pie, is_skill_dependency_only: true }];
    renderManagement();
    const settings = screen.getByRole("button", { name: "tool · line" });
    expect(settings).toBeVisible();
    expect(settings).toHaveTextContent(/^$/);
    expect(screen.queryByText("pie")).toBeNull();
    expect(screen.queryByText("bars")).toBeNull();
    expect(screen.queryByRole("button", { name: /toolPool.configure|toolPool.remove/ })).toBeNull();
  });

  it("groups selected bindings by service and preserves individual local and legacy rows", () => {
    state.editedAgent.tools[0] = { ...line, usage: undefined };
    renderManagement();
    const grid = within(screen.getByTestId("agent-selected-tool-grid"));
    expect(grid.getAllByText("vis")).toHaveLength(1);
    expect(grid.queryByText("MCP", { exact: true })).not.toBeInTheDocument();
    expect(grid.getByText("2/3 tools")).toBeVisible();
    expect(grid.getByText("1/1 tools")).toBeVisible();
    expect(grid.getByText("local")).toBeVisible();
    expect(grid.getByText("legacy")).toBeVisible();
    expect(grid.queryByText("line")).not.toBeInTheDocument();

    const dialog = within(openService());
    expect(dialog.getByRole("checkbox", { name: "line" })).toBeChecked();
    expect(dialog.getByRole("checkbox", { name: "bars" })).not.toBeChecked();
    expect(dialog.getByText("Details for bars")).toBeVisible();
    expect(
      dialog.getByRole("button", { name: "toolPool.configure line" })
    ).toBeVisible();
    expect(
      dialog.queryByRole("button", { name: /resourceVersions.tool/ })
    ).toBeNull();
  });

  it("adds only matching eligible tools in the current service and keeps existing bindings", async () => {
    renderManagement();
    const dialog = within(openService());
    fireEvent.change(dialog.getByRole("textbox"), {
      target: { value: "bars" },
    });
    expect(
      dialog.queryByRole("checkbox", { name: "pie" })
    ).not.toBeInTheDocument();
    fireEvent.click(dialog.getByRole("button", { name: "common.selectAll" }));
    await waitFor(() =>
      expect(state.updateTools).toHaveBeenCalledExactlyOnceWith([
        ...state.editedAgent.tools,
        bars,
      ])
    );
  });

  it("allows removing selected tools even when the catalog is unavailable", () => {
    state.catalog = [];
    renderManagement();
    const dialog = within(openService());
    fireEvent.click(dialog.getByRole("checkbox", { name: "line" }));
    expect(state.updateTools).toHaveBeenCalledExactlyOnceWith([
      pie,
      other,
      local,
      unknown,
    ]);
  });

  it("deselects only checked tools matching the search", () => {
    renderManagement();
    const dialog = within(openService());
    fireEvent.change(dialog.getByRole("textbox"), {
      target: { value: "Details for pie" },
    });
    fireEvent.click(dialog.getByRole("button", { name: "common.deselectAll" }));
    expect(state.updateTools).toHaveBeenCalledExactlyOnceWith([
      line,
      other,
      local,
      unknown,
    ]);
  });

  it("opens configuration when an individually checked tool needs a required parameter", async () => {
    state.merge.mockResolvedValueOnce([
      { name: "api_key", type: "string", required: true, value: undefined },
    ]);
    renderManagement();
    const dialog = within(openService());
    fireEvent.click(dialog.getByRole("checkbox", { name: "bars" }));
    expect(await screen.findByText("Configure bars")).toBeVisible();
    expect(state.updateTools).not.toHaveBeenCalled();
  });

  it("does not commit a delayed selection after switching Agents", async () => {
    let finishLookup: (params: ToolParam[]) => void = () => {};
    state.merge.mockReturnValueOnce(
      new Promise((resolve) => {
        finishLookup = resolve;
      })
    );
    renderManagement();
    const checkbox = within(openService()).getByRole("checkbox", {
      name: "bars",
    });
    fireEvent.click(checkbox);
    expect(checkbox).toBeDisabled();
    state.agentId = 43;
    finishLookup([]);
    await waitFor(() => expect(checkbox).toBeEnabled());
    expect(state.updateTools).not.toHaveBeenCalled();
  });

  it("leaves the draft unchanged after lookup failure and permits retry", async () => {
    state.merge.mockResolvedValueOnce(null);
    renderManagement();
    const checkbox = within(openService()).getByRole("checkbox", {
      name: "bars",
    });
    fireEvent.click(checkbox);
    await waitFor(() => expect(checkbox).toBeEnabled());
    expect(state.updateTools).not.toHaveBeenCalled();
    fireEvent.click(checkbox);
    await waitFor(() => expect(state.updateTools).toHaveBeenCalledTimes(1));
  });

  it("keeps the tool list inspectable in read-only mode", () => {
    state.readOnly = true;
    renderManagement();
    const dialog = within(openService());
    expect(dialog.getByRole("checkbox", { name: "line" })).toBeDisabled();
    expect(dialog.getByRole("checkbox", { name: "bars" })).toBeDisabled();
    expect(
      dialog.queryByRole("button", { name: "common.selectAll" })
    ).not.toBeInTheDocument();
    expect(state.updateTools).not.toHaveBeenCalled();
  });

  it("retains blocked MCP bindings and confirms individual removal", async () => {
    state.catalog = [{ ...line, blocked_by_denylist: true }, pie];
    renderManagement();
    const dialog = within(openService());
    const selected = dialog.getByRole("checkbox", { name: "line" });
    expect(selected).toBeChecked();
    expect(
      dialog.getByRole("button", { name: "toolPool.configure line" })
    ).toBeEnabled();
    fireEvent.click(selected);
    await waitFor(() =>
      expect(screen.getByText("resourceDenylist.removeWarning")).toBeVisible()
    );
    expect(state.updateTools).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "common.cancel" }));
    await waitFor(() =>
      expect(
        screen.queryByText("resourceDenylist.removeWarning")
      ).not.toBeInTheDocument()
    );
    expect(selected).toBeChecked();
    const reopened =
      screen.queryByRole("dialog", { name: "toolPool.mcpSelectService vis" }) ??
      openService();
    fireEvent.click(within(reopened).getByRole("checkbox", { name: "line" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "common.confirm" })
    );
    await waitFor(() =>
      expect(state.updateTools).toHaveBeenCalledExactlyOnceWith([
        pie,
        other,
        local,
        unknown,
      ])
    );
  });

  it("confirms bulk removal when the service includes blocked bindings", async () => {
    state.catalog = [{ ...line, blocked_by_denylist: true }, pie];
    renderManagement();
    fireEvent.click(
      within(openService()).getByRole("button", { name: "common.deselectAll" })
    );
    await waitFor(() =>
      expect(screen.getByText("resourceDenylist.removeWarning")).toBeVisible()
    );
    expect(state.updateTools).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await waitFor(() =>
      expect(state.updateTools).toHaveBeenCalledExactlyOnceWith([
        other,
        local,
        unknown,
      ])
    );
  });

  it("keeps a binding of a service without a grant, explains it and confirms its removal", async () => {
    state.catalog = [{ ...line, mcp_grant_missing: true }, pie];
    renderManagement();
    const service = screen.getByTestId("agent-selected-mcp-service-vis");
    expect(
      service.querySelector('svg[aria-label="toolPool.mcpGrantMissing"]')
    ).not.toBeNull();
    const dialog = within(openService());
    const selected = dialog.getByRole("checkbox", { name: "line" });
    expect(selected).toBeChecked();
    // Saving parameters would enable the tool again, which needs a grant.
    expect(
      dialog.getByRole("button", { name: "toolPool.configure line" })
    ).toBeDisabled();
    expect(
      dialog.getByRole("button", { name: "toolPool.configure pie" })
    ).toBeEnabled();
    fireEvent.click(selected);
    await waitFor(() =>
      expect(
        screen.getByText("toolPool.mcpGrantMissingRemoveWarning")
      ).toBeVisible()
    );
    expect(state.updateTools).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "common.cancel" }));
    await waitFor(() =>
      expect(
        screen.queryByText("toolPool.mcpGrantMissingRemoveWarning")
      ).not.toBeInTheDocument()
    );
    expect(selected).toBeChecked();
    const reopened =
      screen.queryByRole("dialog", { name: "toolPool.mcpSelectService vis" }) ??
      openService();
    fireEvent.click(within(reopened).getByRole("checkbox", { name: "line" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "common.confirm" })
    );
    await waitFor(() =>
      expect(state.updateTools).toHaveBeenCalledExactlyOnceWith([
        pie,
        other,
        local,
        unknown,
      ])
    );
  });

  it("confirms bulk removal when the service includes a binding without a grant", async () => {
    state.catalog = [{ ...line, mcp_grant_missing: true }, pie];
    renderManagement();
    fireEvent.click(
      within(openService()).getByRole("button", { name: "common.deselectAll" })
    );
    await waitFor(() =>
      expect(
        screen.getByText("toolPool.mcpGrantMissingRemoveWarning")
      ).toBeVisible()
    );
    expect(state.updateTools).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await waitFor(() =>
      expect(state.updateTools).toHaveBeenCalledExactlyOnceWith([
        other,
        local,
        unknown,
      ])
    );
  });

  it("does not offer a tool of a service without a grant that is not selected yet", () => {
    state.catalog = [line, pie, { ...bars, mcp_grant_missing: true }];
    renderManagement();
    expect(
      within(screen.getByTestId("agent-selected-tool-grid")).getByText(
        "2/2 tools"
      )
    ).toBeVisible();
    const dialog = within(openService());
    expect(
      dialog.queryByRole("checkbox", { name: "bars" })
    ).not.toBeInTheDocument();
    expect(dialog.queryByText("Details for bars")).not.toBeInTheDocument();
  });

  it("tags an individual binding without a grant, blocks its configuration and confirms removal", async () => {
    state.catalog = [{ ...local, mcp_grant_missing: true }];
    renderManagement();
    const row = screen.getByTestId("agent-selected-tool-5");
    expect(within(row).getByText("toolPool.mcpGrantMissing")).toBeVisible();
    expect(
      screen.getByRole("button", { name: "toolPool.configure local" })
    ).toBeDisabled();
    fireEvent.click(
      screen.getByRole("button", { name: "toolPool.remove local" })
    );
    await screen.findByText("toolPool.mcpGrantMissingRemoveWarning");
    expect(state.updateTools).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await waitFor(() =>
      expect(state.updateTools).toHaveBeenCalledExactlyOnceWith([
        line,
        pie,
        other,
        unknown,
      ])
    );
  });

  it("confirms blocked local removal and does not apply it after switching Agents", async () => {
    state.catalog = [{ ...local, blocked_by_denylist: true }];
    renderManagement();
    expect(screen.getByText("resourceDenylist.existingBinding")).toBeVisible();
    fireEvent.click(
      screen.getByRole("button", { name: "toolPool.remove local" })
    );
    await screen.findByText("resourceDenylist.removeWarning");
    state.agentId = 43;
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
    await waitFor(() =>
      expect(
        screen.queryByText("resourceDenylist.removeWarning")
      ).not.toBeInTheDocument()
    );
    expect(state.updateTools).not.toHaveBeenCalled();
  });
});
