// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App, ConfigProvider } from "antd";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createInstance } from "i18next";
import { I18nextProvider } from "react-i18next";
import { expect, it, vi } from "vitest";

import { AgentRepositoryCopyDialog } from "@/app/resource-space/agent/components/AgentRepositoryCopyDialog";
import en from "@/public/locales/en/common.json";

const { precheck, importAgent } = vi.hoisted(() => ({
  precheck: vi.fn(),
  importAgent: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ locale: "en" }),
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("@/hooks/model/useModelList", () => {
  const models = [
    { id: 21, type: "llm", displayName: "Chat model" },
    {
      id: 22,
      type: "embedding",
      displayName: "Embedding model",
      connect_status: "available",
    },
  ];
  return {
    useModelList: () => ({ availableLlmModels: [models[0]], models }),
  };
});

vi.mock("@/hooks/agentRepository/useAgentRepositoryListings", () => ({
  useRepositoryImportPrecheck: () => ({ data: precheck() }),
  useImportAgentFromRepository: () => ({ mutateAsync: importAgent }),
}));

it("displays the server's knowledge and skill copy names when creating an agent from an official template", async () => {
  precheck.mockReturnValue({
    has_abnormal: true,
    percent: 50,
    items: [
      {
        type: "knowledge_base",
        key: "knowledge_base:faq",
        name: "FAQ",
        available: true,
        resolution_required: true,
        suggested_new_name: "FAQ Copy 2",
      },
      {
        type: "skill",
        key: "skill:Invoices",
        name: "Invoices",
        available: false,
        reason_code: "skill_duplicate",
        suggested_new_name: "Invoices Copy 3",
      },
    ],
  });
  importAgent.mockResolvedValue({ agent_id: 42 });
  const i18n = createInstance();
  await i18n.init({
    lng: "en",
    defaultNS: "common",
    keySeparator: false,
    resources: { en: { common: en } },
  });

  render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <I18nextProvider i18n={i18n}>
        <App>
          <AgentRepositoryCopyDialog
            open
            onOpenChange={vi.fn()}
            listing={{
              agent_repository_id: 10,
              name: "guide",
              status: "shared",
              is_official: true,
            }}
          />
        </App>
      </I18nextProvider>
    </ConfigProvider>
  );

  const drawer = await screen.findByRole("dialog");
  expect(drawer.closest(".ant-drawer-right")).toBeInTheDocument();
  expect(drawer).not.toHaveTextContent("%");
  expect(drawer).toHaveTextContent("Configuration progress · 0/2 ready");
  expect(drawer).toHaveTextContent("Configuration checklist");
  const createKnowledgeBase = await screen.findByRole("radio", {
    name: /Create a new knowledge base.*FAQ Copy 2/,
  });
  expect(
    screen.getByRole("radio", { name: /Install as new skill.*Invoices Copy 3/ })
  ).toBeChecked();
  await userEvent.click(createKnowledgeBase);
  await userEvent.click(
    screen.getByRole("button", { name: "Create from template" })
  );
  await waitFor(() =>
    expect(importAgent).toHaveBeenCalledExactlyOnceWith({
      agentRepositoryId: 10,
      skillResolutions: [
        {
          skill_name: "Invoices",
          action: "rename",
          new_name: "Invoices Copy 3",
        },
      ],
      modelOptions: {
        modelIds: { guide: 21 },
        embeddingModelIds: { guide: 22 },
        knowledgeBaseResolutions: [
          { knowledge_name: "FAQ", action: "create_new" },
        ],
      },
    })
  );
});
