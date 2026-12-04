// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { afterEach, describe, expect, it, vi } from "vitest";
import AgentConfigActions from "@/app/agents/components/agent-config-actions";
import translations from "@/public/locales/zh/common.json";

const { replace, reset } = vi.hoisted(() => ({
  replace: vi.fn(),
  reset: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  usePathname: () => "/zh/agents/266",
  useParams: () => ({ agentId: "266", locale: "zh" }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: keyof typeof translations, options?: { references?: string }) => {
      const label = translations[key];
      return (typeof label === "string" ? label : key).replace(
        "{{references}}",
        () => options?.references ?? ""
      );
    },
  }),
}));
vi.mock("@/hooks/useConfirmModal", () => ({
  useConfirmModal: () => ({
    confirm: ({ onOk }: { onOk: () => void }) => onOk(),
  }),
}));
vi.mock("@/hooks/agent/useAgentInfo", () => ({
  useAgentInfo: () => ({ agentInfo: null }),
}));
vi.mock("@/hooks/agentRepository/useAgentRepositoryListings", () => ({
  useCreateAgentRepositoryListing: () => ({ isPending: false }),
}));
vi.mock("@/stores/agentStore", () => ({
  useAgentStore: (selector: (state: { reset: typeof reset }) => unknown) =>
    selector({ reset }),
}));
vi.mock("@/lib/auth", () => ({
  getAuthHeaders: () => ({ "Content-Type": "application/json" }),
}));

function confirmDeletion(response: Response) {
  const request = vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", request);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App>
        <AgentConfigActions
          agentId={266}
          agentName="我的智能体031"
          readOnly={false}
          variant="table"
        />
      </App>
    </QueryClientProvider>
  );
  fireEvent.click(
    screen.getByRole("button", {
      name: translations["agent.contextMenu.delete"],
    })
  );
  return request;
}

afterEach(() => vi.unstubAllGlobals());

describe("agent deletion feedback", () => {
  it("shows the referencing draft and published version after a 409 and stays on the page", async () => {
    const request = confirmDeletion(
      Response.json(
        {
          detail: {
            code: "agent_version_in_use",
            details: {
              references: [
                {
                  agent_id: 272,
                  version_no: 0,
                  display_name: "搜索智能体哈哈",
                },
                {
                  agent_id: 272,
                  version_no: 4,
                  display_name: "搜索智能体哈哈",
                },
              ],
            },
          },
        },
        { status: 409 }
      )
    );

    expect(
      await screen.findByText(/搜索智能体哈哈 \(草稿\).*搜索智能体哈哈 \(v4\)/)
    ).toBeInTheDocument();
    expect(request).toHaveBeenCalledWith(
      expect.stringMatching(/\/api\/agent$/),
      expect.objectContaining({
        method: "DELETE",
        body: JSON.stringify({ agent_id: 266 }),
      })
    );
    expect(screen.queryByText("智能体删除成功")).not.toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
    expect(reset).not.toHaveBeenCalled();
  });

  it("explains the conflict when no reference names are visible", async () => {
    confirmDeletion(
      Response.json(
        {
          detail: { code: "agent_version_in_use", details: { references: [] } },
        },
        { status: 409 }
      )
    );
    expect(
      await screen.findByText(translations["agent.collaborative.delete.inUse"])
    ).toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });

  it("shows a localized failure for an unexpected error", async () => {
    confirmDeletion(
      Response.json({ detail: "Agent delete error." }, { status: 500 })
    );
    expect(await screen.findByText("智能体删除失败")).toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });

  it("shows success and leaves the detail page after a successful delete", async () => {
    confirmDeletion(Response.json({}));
    expect(await screen.findByText("智能体删除成功")).toBeInTheDocument();
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/zh/agents"));
    expect(reset).toHaveBeenCalledOnce();
  });
});
