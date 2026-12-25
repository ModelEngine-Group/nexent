// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { App, ConfigProvider } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AidpKnowledgeFilesPage from "@/ext_components/aidp/pages/knowledge-files/AidpKnowledgeFilesPage";
import type { AidpKnowledgeBaseItem } from "@/ext_components/aidp/shared/types/knowledge";
import type { GrantDraft } from "@/types/resourceGrant";

const state = vi.hoisted(() => ({
  user: { id: "editor", tenantId: "tenant", role: "DEV" },
  fullScope: false,
  draft: { scope: "groups", items: [] } as GrantDraft,
  save: vi.fn(),
  detail: vi.fn(),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: state.user, groupIds: [1, 2] }),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({ enableAidpKnowledge: true, isDeploymentReady: true }),
}));
vi.mock("@/hooks/permission/usePermission", () => ({
  usePermission: () => ({
    can: (key: string) => key === "aidp_kb:full_scope" && state.fullScope,
  }),
}));
vi.mock("@/ext_components/aidp/shared/hooks/useAidpGroupOptions", () => ({
  useAidpGroupOptions: () => ({ groupOptions: [], canReadGroups: false }),
}));
vi.mock("@/ext_components/aidp/shared/services/aidpKnowledgeService", () => ({
  default: { setPermission: state.save, getKb: state.detail },
}));
vi.mock(
  "@/ext_components/aidp/pages/knowledge-files/AidpKnowledgeInformationTab",
  () => ({
    default: ({ onEditPermissions }: { onEditPermissions: () => void }) => (
      <button onClick={onEditPermissions}>edit grants</button>
    ),
  })
);
vi.mock("@/components/common/resource-grant/ResourceGrantField", () => ({
  ResourceGrantField: ({
    onChange,
    value,
  }: {
    onChange: (draft: GrantDraft) => void;
    value?: GrantDraft;
  }) => (
    <button type="button" onClick={() => onChange(state.draft)}>
      {value ? "draft" : "saved grants"}
    </button>
  ),
}));

const group = (id: number, action: "view" | "edit") => ({
  group_id: id,
  action,
  group_name: String(id),
  group_path: String(id),
});
const saved = {
  success: true,
  permissions_saved: true,
  metadata_status: "unchanged",
};

function openSettings() {
  const kb = {
    kds_id: "kb",
    kds_name: "KB",
    permission: "EDIT",
    created_by: "owner",
    group_ids: [1, 2],
  } as AidpKnowledgeBaseItem;
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const scope = ["aidpKnowledge", "tenant", state.user.id];
  const detailKey = [...scope, "detail", "kb"];
  const grantKey = ["resource-grant", "aidp_kb", "kb"];
  const listKey = [...scope, "list", { page: 1 }];
  client.setQueryData(detailKey, kb);
  client.setQueryData(grantKey, {
    scope: "groups",
    items: [group(1, "edit"), group(2, "edit")],
  });
  client.setQueryData(listKey, [kb]);
  state.detail.mockResolvedValue(kb);
  const back = vi.fn();
  const updated = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <ConfigProvider theme={{ token: { motion: false } }}>
        <App>
          <AidpKnowledgeFilesPage
            knowledgeBase={kb}
            initialTab="information"
            onBack={back}
            onUpdated={updated}
            onDelete={vi.fn()}
            onOpenFile={vi.fn()}
            onFolderChange={vi.fn()}
          />
        </App>
      </ConfigProvider>
    </QueryClientProvider>
  );
  fireEvent.click(screen.getByText("edit grants"));
  fireEvent.click(screen.getByText("saved grants"));
  fireEvent.click(screen.getByText("common.confirm"));
  return { client, detailKey, grantKey, listKey, back, updated };
}

async function answerWarning(accept: boolean, view = false) {
  const text = await screen.findByText(
    view
      ? "resourceGrant.knowledgeEditWarning"
      : "resourceGrant.knowledgeRevokeWarning"
  );
  const dialog = within(text.closest('[role="dialog"]') as HTMLElement);
  expect(state.save).not.toHaveBeenCalled();
  fireEvent.click(
    dialog.getByText(accept ? "common.confirm" : "common.cancel")
  );
}

describe("AIDP knowledge grant changes", () => {
  beforeEach(() => {
    state.user = { id: "editor", tenantId: "tenant", role: "DEV" };
    state.fullScope = false;
    state.draft = { scope: "groups", items: [] };
    state.save.mockReset().mockResolvedValue(saved);
  });

  it("discards a cancelled change without saving or leaving", async () => {
    const { back, updated } = openSettings();
    await answerWarning(false);
    await screen.findByText("saved grants");
    expect(state.save).not.toHaveBeenCalled();
    expect(back).not.toHaveBeenCalled();
    expect(updated).not.toHaveBeenCalled();
  });

  it.each(["clear", "other group", "view", "metadata failed"])(
    "exits only after grants are committed: %s",
    async (scenario) => {
      if (scenario === "view") state.draft.items = [group(2, "view")];
      if (scenario === "other group") state.draft.items = [group(3, "edit")];
      let finish!: () => void;
      state.save.mockReturnValueOnce(
        new Promise((resolve) => {
          finish = () =>
            resolve(
              scenario === "metadata failed"
                ? { ...saved, success: false, metadata_status: "failed" }
                : saved
            );
        })
      );
      const { client, detailKey, grantKey, listKey, back, updated } =
        openSettings();
      await answerWarning(true, scenario === "view");
      await waitFor(() => expect(state.save).toHaveBeenCalledOnce());
      expect(back).not.toHaveBeenCalled();
      finish();
      await waitFor(() => expect(back).toHaveBeenCalledOnce());
      expect(updated).not.toHaveBeenCalled();
      expect(state.detail).not.toHaveBeenCalled();
      expect(client.getQueryState(detailKey)?.isInvalidated).toBe(true);
      expect(client.getQueryState(grantKey)?.isInvalidated).toBe(true);
      expect(client.getQueryState(listKey)?.isInvalidated).toBe(true);
    }
  );

  it("stays in the form after an unsuccessful write", async () => {
    state.save.mockResolvedValueOnce({
      ...saved,
      success: false,
      permissions_saved: false,
    });
    const { client, detailKey, back } = openSettings();
    await answerWarning(true);
    await screen.findByText("aidpKnowledge.updateKbFailed");
    expect(screen.getByText("draft")).toBeInTheDocument();
    expect(client.getQueryData(detailKey)).toBeDefined();
    expect(back).not.toHaveBeenCalled();
  });

  it.each(["owner", "admin", "full scope", "second group"])(
    "keeps editing without a warning: %s",
    async (scenario) => {
      if (scenario === "owner") state.user.id = "owner";
      if (scenario === "admin") state.user.role = "ADMIN";
      if (scenario === "full scope") state.fullScope = true;
      if (scenario === "second group")
        state.draft.items = [group(1, "view"), group(2, "edit")];
      const { back, updated } = openSettings();
      await waitFor(() => expect(updated).toHaveBeenCalledOnce());
      expect(state.detail).toHaveBeenCalledOnce();
      expect(back).not.toHaveBeenCalled();
    }
  );
});
