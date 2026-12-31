// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import React from "react";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { ConfigProvider, message } from "antd";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { VersionCardItem } from "@/app/agents/versions/agent-version-card";
import { canTakeDownAgentListing } from "@/lib/agentRepositoryTakeDown";
import { pickApplyListingPrefillSource } from "@/lib/agentRepositoryMine";
import type { AgentRepositoryListingItem } from "@/types/agentRepository";

const api = vi.hoisted(() => ({
  versions: [1, 2].map((version_no) => ({
    version_no,
    version_name: "Release " + version_no,
    status: "published",
    release_note: "",
    source_type: "",
    source_version_no: 0,
    create_time: "",
    update_time: "",
  })),
  compare: vi.fn(),
  rollback: vi.fn(),
  delete: vi.fn(),
  invalidate: vi.fn(),
  refresh: vi.fn(),
  invalidateQueries: vi.fn(),
}));
vi.mock("react-i18next", async (original) => ({
  ...(await original<typeof import("react-i18next")>()),
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { tenantId: "a" } }),
}));
vi.mock("@/hooks/agent/useAgentList", () => ({
  useAgentList: () => ({ agents: [{ id: "42", permission: "EDIT" }] }),
}));
vi.mock("@/hooks/agent/useAgentVersionList", () => ({
  useAgentVersionList: () => ({
    agentVersionList: api.versions,
    invalidate: api.invalidate,
  }),
}));
vi.mock("@/hooks/agent/useAgentVersionDetail", () => ({
  useAgentVersionDetail: () => ({ agentVersionDetail: null }),
}));
vi.mock("@/hooks/agent/useToolList", () => ({
  useToolList: () => ({ tools: [] }),
}));
vi.mock("@/hooks/model/useModelList", () => ({
  useModelList: () => ({ llmModels: [], availableLlmModels: [] }),
}));
vi.mock("@/stores/agentStore", () => ({
  useAgentStore: { getState: () => ({ currentAgentId: null }) },
}));
vi.mock("@tanstack/react-query", () => ({
  useQueryClient: () => ({ invalidateQueries: api.invalidateQueries }),
}));
vi.mock("@/services/agentVersionService", () => ({
  compareVersions: api.compare,
  rollbackVersion: api.rollback,
  deleteVersion: api.delete,
}));
vi.mock("@/app/agents/versions/AgentVersionPubulishModal", () => ({
  default: () => null,
}));
vi.mock("@/app/newchat/assistant-ui/thread", () => ({ Thread: () => null }));
vi.mock("@/app/newchat/assistant-ui/composer", () => ({
  Composer: () => null,
}));
vi.mock("@/app/newchat/ui/model-selector", () => ({
  ModelSelector: () => null,
}));
vi.mock("@/app/newchat/adapter/remote-chat-model-adapter", () => ({
  remoteChatModelAdapter: {},
}));

describe("UT-FE-021 version card", () => {
  const readStyle = window.getComputedStyle.bind(window);
  beforeEach(() => {
    // jsdom has no pseudo-element layout for Ant Design's scrollbar probe.
    vi.spyOn(window, "getComputedStyle").mockImplementation((element) =>
      readStyle(element),
    );
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  async function menu(current = 2) {
    const { container } = render(
      <ConfigProvider theme={{ token: { motion: false } }}>
        <VersionCardItem
          version={api.versions[0]}
          agentId={42}
          currentVersionNo={current}
          onRefreshAgentInfo={api.refresh}
        />
      </ConfigProvider>,
    );
    fireEvent.click(container.querySelector("button.ant-dropdown-trigger")!);
    return within(await screen.findByRole("menu"));
  }

  it("disables rollback and deletion for the current version", async () => {
    const actions = await menu(1);
    for (const name of ["agent.version.rollback", "common.delete"]) {
      expect(actions.getByRole("menuitem", { name })).toHaveAttribute(
        "aria-disabled",
        "true",
      );
    }
  });

  for (const action of ["rollback", "delete"] as const) {
    async function openDialog() {
      const detail = (index: number) => ({
        version: api.versions[index],
        name: "Agent " + (index + 1),
        model_name: "Model",
        agent_id: 42,
        tools: [],
        max_steps: 5,
        description: "",
        enabled: true,
        tenant_id: "a",
      });
      api.compare.mockResolvedValue({
        success: true,
        data: { version_a: detail(1), version_b: detail(0), differences: [] },
      });
      const actions = await menu();
      const name =
        action === "rollback" ? "agent.version.rollback" : "common.delete";
      fireEvent.click(actions.getByRole("menuitem", { name }));
      const dialog = within(await screen.findByRole("dialog"));
      if (action === "rollback") {
        const table = await dialog.findByRole("table");
        expect(api.compare).toHaveBeenCalledWith(42, 2, 1);
        expect(table).toHaveTextContent("Agent 2");
        expect(table).toHaveTextContent("Agent 1");
      }
      expect(api[action]).not.toHaveBeenCalled();
      return dialog;
    }

    const confirm =
      action === "rollback" ? "agent.version.confirmRollback" : "common.delete";
    it("cancels " + action + " without writing", async () => {
      const dialog = await openDialog();
      fireEvent.click(dialog.getByRole("button", { name: "common.cancel" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(api.rollback).not.toHaveBeenCalled();
      expect(api.delete).not.toHaveBeenCalled();
      expect(api.invalidate).not.toHaveBeenCalled();
    });

    it("confirms " + action + " once and refreshes the lists", async () => {
      vi.spyOn(message, "success").mockImplementation(vi.fn());
      api[action].mockResolvedValueOnce({ success: true });
      const dialog = await openDialog();
      fireEvent.click(dialog.getByRole("button", { name: confirm }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(api[action]).toHaveBeenCalledTimes(1);
      expect(api[action]).toHaveBeenCalledWith(42, 1);
      expect(
        action === "rollback" ? api.delete : api.rollback,
      ).not.toHaveBeenCalled();
      expect(api.invalidate).toHaveBeenCalledTimes(1);
      expect(api.invalidateQueries).toHaveBeenCalledWith({
        queryKey: ["agents"],
      });
      expect(api.refresh).toHaveBeenCalledTimes(action === "rollback" ? 1 : 0);
      expect(message.success).toHaveBeenCalledWith(
        "agent.version." + action + "Success",
      );
    });

    it("keeps the dialog open on failed " + action, async () => {
      vi.spyOn(message, "success").mockImplementation(vi.fn());
      vi.spyOn(message, "error").mockImplementation(vi.fn());
      api[action].mockResolvedValueOnce({
        success: false,
        message: "rejected",
      });
      const dialog = await openDialog();
      fireEvent.click(dialog.getByRole("button", { name: confirm }));
      await waitFor(() =>
        expect(message.error).toHaveBeenCalledWith("rejected"),
      );
      expect(api[action]).toHaveBeenCalledTimes(1);
      expect(message.success).not.toHaveBeenCalled();
      expect(api.invalidate).not.toHaveBeenCalled();
      expect(api.invalidateQueries).not.toHaveBeenCalled();
      expect(api.refresh).not.toHaveBeenCalled();
      await waitFor(() =>
        expect(dialog.getByRole("button", { name: confirm })).toBeEnabled(),
      );
    });
  }
});

describe("UT-FE-021 Agent repository version actions", () => {
  const actor = {
    user: { tenantId: "a", role: "DEV" as const },
    showAdminMenu: false,
    isDeveloper: true,
  };
  const shared = {
    status: "shared",
    version_label: "v2",
    is_official: false,
    is_publisher: true,
    publisher_tenant_id: "a",
  } as AgentRepositoryListingItem;
  const pending = {
    ...shared,
    status: "pending_review" as const,
    version_label: "v3",
  };

  it("permits a developer to take down only their own shared tenant listing", () => {
    expect(canTakeDownAgentListing(shared, actor)).toBe(true);
    expect(canTakeDownAgentListing(pending, actor)).toBe(false);
    expect(
      canTakeDownAgentListing({ ...shared, is_publisher: false }, actor),
    ).toBe(false);
    expect(
      canTakeDownAgentListing({ ...shared, publisher_tenant_id: "b" }, actor),
    ).toBe(false);
  });

  it("prefers the current version, otherwise uses a shared version only", () => {
    expect(pickApplyListingPrefillSource([pending, shared], "v3")).toBe(
      pending,
    );
    expect(pickApplyListingPrefillSource([pending, shared], "v4")).toBe(shared);
    expect(pickApplyListingPrefillSource([pending])).toBeNull();
  });
});
