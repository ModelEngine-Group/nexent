// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { KnowledgeBaseEditModal } from "@/app/knowledges/components/knowledge/KnowledgeBaseEditModal";
import type { KnowledgeBase } from "@/types/knowledgeBase";
import knowledgeBaseService from "@/services/knowledgeBaseService";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/hooks/permission/usePermission", () => ({
  usePermission: () => ({ can: () => true }),
}));
vi.mock("@/services/knowledgeBaseService", () => ({
  default: { updateKnowledgeBase: vi.fn() },
}));
vi.mock("@/services/knowledgeBasePollingService", () => ({
  default: { triggerKnowledgeBaseListUpdate: vi.fn() },
}));
vi.mock("@/services/uploadService", () => ({
  checkKnowledgeBaseName: vi.fn(),
}));
vi.mock("@/components/common/resource-grant/ResourceGrantField", () => ({
  ResourceGrantField: () => <div data-testid="grant-field" />,
}));

const knowledgeBase = {
  id: "index-1",
  name: "Records",
  group_ids: [7],
  permission: "EDIT",
} as KnowledgeBase;

function showModal(record: KnowledgeBase) {
  render(
    <KnowledgeBaseEditModal
      open
      knowledgeBase={record}
      tenantId="tenant-1"
      onCancel={vi.fn()}
      onSuccess={vi.fn()}
    />
  );
}

it("saves the knowledge base name without submitting any grant fields", async () => {
  showModal(knowledgeBase);
  expect(screen.queryByTestId("grant-field")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
  await waitFor(() =>
    expect(knowledgeBaseService.updateKnowledgeBase).toHaveBeenCalledExactlyOnceWith(
      "index-1",
      { knowledge_name: "Records" }
    )
  );
});

it("keeps the read-only grant view without a save action", async () => {
  showModal({ ...knowledgeBase, permission: "READ_ONLY" });
  await waitFor(() => expect(screen.getByTestId("grant-field")).toBeVisible());
  expect(screen.queryByRole("button", { name: "common.confirm" })).toBeNull();
});
