// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { render, screen, waitFor } from "@testing-library/react";
import { createInstance } from "i18next";
import userEvent from "@testing-library/user-event";
import { App as AntdApp } from "antd";
import { I18nextProvider } from "react-i18next";
import { describe, expect, it, vi } from "vitest";
import AidpKnowledgeDetailPage from "@/ext_components/aidp/pages/knowledge-files/AidpKnowledgeDetailPage";
import zh from "@/public/locales/zh/common.json";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useParams: () => ({ locale: "zh" }),
  useSearchParams: () => new URLSearchParams("kb=356"),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({ enableAidpKnowledge: true, isDeploymentReady: true }),
}));
vi.mock("@/ext_components/aidp/shared/hooks/useAidpKnowledgeCache", () => ({
  useAidpKnowledgeCache: () => ({
    updateKnowledgeBase: vi.fn(),
    fetchKnowledgeBase: vi.fn(async () => ({ kds_name: "示例知识库" })),
  }),
}));
vi.mock(
  "@/ext_components/aidp/pages/knowledge-list/hooks/useAidpKnowledgeList",
  () => ({
    useDeleteAidpKnowledgeBase: () => ({
      mutateAsync: vi.fn(async () => undefined),
    }),
  })
);
vi.mock("@/hooks/useErrorHandler", () => ({
  useErrorHandler: () => ({ handleError: vi.fn() }),
}));
vi.mock(
  "@/ext_components/aidp/pages/knowledge-files/AidpKnowledgeFilesPage",
  () => ({
    // Stand-in exposing the delete callback so the confirm dialog can be
    // triggered without rendering the whole files page.
    default: ({
      knowledgeBase,
      onDelete,
    }: {
      knowledgeBase: { kds_id: string; kds_name: string };
      onDelete: (target: { kds_id: string; kds_name: string }) => void;
    }) => (
      <button type="button" onClick={() => onDelete(knowledgeBase)}>
        trigger-delete
      </button>
    ),
  })
);

async function mountPage() {
  const i18n = createInstance();
  await i18n.init({
    lng: "zh",
    defaultNS: "common",
    resources: { zh: { common: zh } },
  });
  return render(
    <I18nextProvider i18n={i18n}>
      <AntdApp>
        <AidpKnowledgeDetailPage />
      </AntdApp>
    </I18nextProvider>
  );
}

describe("AIDP knowledge base detail delete confirmation", () => {
  // Regression (P2-09): the confirm dialog title rendered the unreplaced
  // {{name}} placeholder because the interpolation argument was passed to
  // the content (which has no placeholder) instead of the title.
  it("interpolates the knowledge base name into the delete confirm title", async () => {
    await mountPage();

    const trigger = await screen.findByText("trigger-delete");
    await userEvent.click(trigger);

    const dialog = await screen.findByRole("dialog", {
      name: "删除知识库“示例知识库”？",
    });
    await waitFor(() => expect(dialog).toBeVisible());
    expect(screen.getByText("删除后无法恢复。")).toBeVisible();
    expect(document.querySelector(".ant-modal")).not.toBeNull();
    // No unreplaced placeholder may leak into the dialog.
    const modalText = document.querySelector(".ant-modal")?.textContent ?? "";
    expect(modalText).not.toContain("{{");
  });
});
