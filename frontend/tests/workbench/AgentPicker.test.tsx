// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import { beforeEach, expect, it, vi } from "vitest";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { createInstance } from "i18next";
import { I18nextProvider } from "react-i18next";
import zh from "@/public/locales/zh/common.json";
import en from "@/public/locales/en/common.json";
import { ConfigProvider } from "antd";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AgentPicker } from "@/features/workbench/components/AgentPicker";
import {
  fetchAgentRepositoryListings,
  fetchRepositoryImportPrecheck,
  importAgentFromRepository,
} from "@/services/agentRepositoryService";
import { fetchPublishedAgentList } from "@/services/agentConfigService";
import type { Agent } from "@/types/agentConfig";

vi.mock("@/services/agentRepositoryService", () => ({
  fetchAgentRepositoryListings: vi.fn(),
  fetchRepositoryImportPrecheck: vi.fn(),
  importAgentFromRepository: vi.fn(),
}));
vi.mock("@/services/agentConfigService", () => ({
  fetchPublishedAgentList: vi.fn(),
}));
vi.mock("@/features/workbench/hooks/useResourceTags", () => ({
  useResourceTags: () => ({
    definitions: [],
    predicates: empty,
    visibleIds: null,
  }),
}));
const routerPush = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: routerPush }) }));
const empty = vi.hoisted(() => []);

it.each([
  ["zh", "导入预检", "取消", "导入并选择", "Invoice Skill 副本 2"],
  [
    "en",
    "Import precheck",
    "Cancel",
    "Import and select",
    "Invoice Skill Copy 2",
  ],
])(
  "localizes import precheck actions and displays the server's skill name in %s",
  async (language, title, cancel, confirm, skillCopyName) => {
    vi.mocked(fetchRepositoryImportPrecheck).mockResolvedValue({
      agent_repository_id: 20,
      display_name: "Repository A",
      has_abnormal: true,
      available_count: 0,
      total_count: 1,
      percent: 0,
      items: [
        {
          type: "skill",
          key: "invoice",
          name: "Invoice Skill",
          available: false,
          reason_code: "skill_duplicate",
          suggested_new_name: skillCopyName,
        },
      ],
    });
    const i18n = createInstance();
    await i18n.init({
      lng: language,
      fallbackLng: "zh",
      defaultNS: "common",
      keySeparator: false,
      resources: { zh: { common: zh }, en: { common: en } },
    });
    const client = new QueryClient();
    render(
      <ConfigProvider theme={{ token: { motion: false } }}>
        <I18nextProvider i18n={i18n}>
          <QueryClientProvider client={client}>
            <AgentPicker
              open
              agents={[]}
              onSelect={vi.fn()}
              onCancel={vi.fn()}
            />
          </QueryClientProvider>
        </I18nextProvider>
      </ConfigProvider>
    );
    await userEvent.click(
      screen.getByRole("tab", {
        name: language === "zh" ? "仓库" : "Repository",
      })
    );
    const repositoryCard = await screen.findByRole("option", {
      name: /Repository A/,
    });
    await waitFor(() =>
      expect(repositoryCard).toHaveAttribute("aria-disabled", "false")
    );
    await userEvent.click(repositoryCard);
    await waitFor(() =>
      expect(fetchRepositoryImportPrecheck).toHaveBeenCalledWith(20)
    );
    const modalTitle = await screen.findByText(title);
    // AntD's test-only IDs collide between the pagination Select and Modal.
    const dialog = modalTitle.closest('[role="dialog"]') as HTMLElement;
    expect(dialog).not.toBeNull();
    await waitFor(() => expect(dialog).toBeVisible());
    expect(dialog).toHaveTextContent(skillCopyName);
    expect(within(dialog).getByRole("button", { name: confirm })).toBeEnabled();
    await userEvent.click(
      within(dialog).getByRole("button", {
        name: language === "zh" ? /^取\s*消$/ : cancel,
      })
    );
    await waitFor(() => expect(dialog).not.toBeVisible());
    expect(importAgentFromRepository).not.toHaveBeenCalled();
    client.clear();
  }
);
const agent = {
  id: "8",
  name: "Agent A",
  current_version_no: 3,
  is_available: true,
} as Agent;
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(fetchAgentRepositoryListings).mockResolvedValue({
    items: [
      { agent_repository_id: 20, name: "Repository A", status: "shared" },
    ],
  });
  vi.mocked(fetchRepositoryImportPrecheck).mockResolvedValue({
    agent_repository_id: 20,
    display_name: "Repository A",
    has_abnormal: false,
    available_count: 0,
    total_count: 0,
    percent: 100,
    items: [],
  });
  vi.mocked(importAgentFromRepository).mockResolvedValue({ agent_id: 99 });
});
it("selects an Agent from the shared configuration card without an edit action", async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentPicker
        open
        agents={[{ ...agent, description: "Agent details", tags: ["Finance"] }]}
        onSelect={vi.fn()}
        onCancel={vi.fn()}
      />
    </QueryClientProvider>
  );

  for (const part of [
    "search",
    "selection",
    "list-heading",
    "tabs",
    "list-content",
    "pagination",
  ]) {
    expect(
      document.querySelector(`[data-picker-part="${part}"]`)
    ).not.toBeNull();
  }
  expect(
    screen.queryByRole("button", { name: "管理标签" })
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "本地智能体" })
  ).not.toBeInTheDocument();
  expect(screen.getByRole("tab", { name: "我的" })).toHaveAttribute(
    "aria-selected",
    "true"
  );
  expect(
    screen.queryByRole("button", { name: "编辑" })
  ).not.toBeInTheDocument();
  const option = screen.getByRole("option", { name: "Agent A" });
  expect(option).toHaveTextContent("Agent details");
  expect(option).toHaveTextContent("Finance");
  expect(option).toHaveAttribute("data-resource-agent-card");
  expect(option.querySelector(".ant-avatar")).not.toBeNull();
  expect(option).toHaveTextContent("3");
  expect(screen.queryByText("v3")).not.toBeInTheDocument();
  await userEvent.click(option);
  expect(option).toHaveAttribute("aria-selected", "true");
  expect(routerPush).not.toHaveBeenCalled();
});
it("paginates ten agents and resets the page on search", async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentPicker
        open
        agents={Array.from({ length: 11 }, (_, index) => ({
          ...agent,
          id: String(index + 1),
          name: `Paged Agent ${index + 1}`,
          display_name: `Paged Agent ${index + 1}`,
          is_available: true,
        }))}
        onSelect={vi.fn()}
        onCancel={vi.fn()}
      />
    </QueryClientProvider>
  );
  expect(screen.getAllByRole("option")).toHaveLength(10);
  await userEvent.click(screen.getByRole("button", { name: "2" }));
  expect(screen.getAllByRole("option")).toHaveLength(1);
  await userEvent.type(
    screen.getByPlaceholderText("搜索智能体名称或描述"),
    "Paged Agent 1"
  );
  expect(
    screen.getByRole("option", { name: "Paged Agent 1" })
  ).toBeInTheDocument();
});

it("shows bulk actions and selects all available agents across pages", async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentPicker
        open
        multiple
        agents={Array.from({ length: 7 }, (_, index) => ({
          ...agent,
          id: String(index + 1),
          name: `Bulk ${index + 1}`,
          display_name: `Bulk ${index + 1}`,
          is_available: index !== 6,
        }))}
        onSelect={vi.fn()}
        onCancel={vi.fn()}
      />
    </QueryClientProvider>
  );
  await userEvent.click(screen.getByRole("checkbox", { name: "全选" }));
  expect(
    screen
      .getAllByRole("option")
      .filter((item) => item.getAttribute("aria-disabled") !== "true")
      .every((item) => item.getAttribute("aria-selected") === "true")
  ).toBe(true);
  await userEvent.click(screen.getByRole("checkbox", { name: "全选" }));
  expect(
    screen
      .getAllByRole("option")
      .every((item) => item.getAttribute("aria-selected") === "false")
  ).toBe(true);
});

function mount() {
  const onSelect = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentPicker
        open
        agents={[agent]}
        selectedId="7"
        onSelect={onSelect}
        onCancel={vi.fn()}
      />
    </QueryClientProvider>
  );
  return onSelect;
}

it("opening and confirming preserves the declared internal agent order", async () => {
  const confirm = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentPicker
        open
        multiple
        agents={[agent, { ...agent, id: "9", name: "Agent B" }]}
        selectedIds={["9", "8"]}
        onSelect={vi.fn()}
        onConfirm={confirm}
        onCancel={vi.fn()}
      />
    </QueryClientProvider>
  );
  await userEvent.click(screen.getByRole("button", { name: "确认" }));
  expect(confirm.mock.calls[0][0].map((item: Agent) => item.id)).toEqual([
    "9",
    "8",
  ]);
});

it("a rejected mount confirmation keeps the draft open for retry", async () => {
  const confirm = vi.fn().mockRejectedValue(new Error("Mount unavailable"));
  const cancel = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentPicker
        open
        multiple
        agents={[agent]}
        onSelect={vi.fn()}
        onConfirm={confirm}
        onCancel={cancel}
      />
    </QueryClientProvider>
  );
  await userEvent.click(screen.getByRole("option", { name: "Agent A" }));
  await userEvent.click(screen.getByRole("button", { name: "确认" }));
  await screen.findByText("Mount unavailable");
  expect(cancel).not.toHaveBeenCalled();
  expect(screen.getByRole("option", { name: "Agent A" })).toHaveAttribute(
    "aria-selected",
    "true"
  );
  confirm.mockResolvedValue(undefined);
  await userEvent.click(screen.getByRole("button", { name: "确认" }));
  await waitFor(() => expect(cancel).toHaveBeenCalledOnce());
});

it("internal agent selection caps mounts at eight across pages", async () => {
  const confirm = vi.fn();
  const agents = Array.from({ length: 11 }, (_, i) => ({
    ...agent,
    id: String(i + 1),
    name: `Limit Agent ${i + 1}`,
    display_name: `Limit Agent ${i + 1}`,
  }));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentPicker
        open
        multiple
        agents={agents}
        onSelect={vi.fn()}
        onConfirm={confirm}
        onCancel={vi.fn()}
      />
    </QueryClientProvider>
  );
  for (let n = 1; n <= 8; n++)
    await userEvent.click(
      screen.getByRole("option", { name: `Limit Agent ${n}` })
    );
  await userEvent.click(screen.getByRole("button", { name: "2" }));
  await userEvent.click(screen.getByRole("option", { name: "Limit Agent 11" }));
  await screen.findByText("最多选择 8 个智能体");
  expect(
    screen.getByRole("option", { name: "Limit Agent 11" })
  ).toHaveAttribute("aria-selected", "false");
  await userEvent.click(screen.getByRole("button", { name: "确认" }));
  expect(confirm.mock.calls[0][0]).toHaveLength(8);
});
it("keeps the multiple selection picker free of edit navigation", async () => {
  mount();
  expect(
    screen.queryByRole("button", { name: "编辑" })
  ).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("option", { name: "Agent A" }));
  expect(screen.getByRole("option", { name: "Agent A" })).toHaveAttribute(
    "aria-selected",
    "true"
  );
  expect(routerPush).not.toHaveBeenCalled();
});
it("shows the backend unavailable reason and only one published version badge", async () => {
  const select = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentPicker
        open
        agents={[
          {
            ...agent,
            is_available: false,
            unavailable_reasons: ["Missing model dependency"],
          },
        ]}
        onSelect={select}
        onCancel={vi.fn()}
      />
    </QueryClientProvider>
  );
  const card = screen.getByRole("option", { name: "Agent A" });
  expect(card).toHaveAttribute("aria-disabled", "true");
  expect(card).toHaveAttribute("tabindex", "-1");
  expect(card).toHaveAccessibleDescription("Missing model dependency");
  expect(screen.queryByText("v3")).not.toBeInTheDocument();
  await userEvent.click(card);
  expect(select).not.toHaveBeenCalled();
});
it("UT-FE-WB-019 selecting a published Agent remains pending until confirmation", async () => {
  const select = mount();
  await userEvent.click(screen.getByRole("option", { name: /Agent A/ }));
  expect(select).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "确认" }));
  expect(select).toHaveBeenCalledExactlyOnceWith(agent);
  expect(importAgentFromRepository).not.toHaveBeenCalled();
});
it("multi-agent select-all remains pending and cancel does not apply it", async () => {
  const confirm = vi.fn();
  const cancel = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentPicker
        open
        multiple
        agents={[agent, { ...agent, id: "9", name: "Agent B" }]}
        onSelect={vi.fn()}
        onConfirm={confirm}
        onCancel={cancel}
      />
    </QueryClientProvider>
  );
  await userEvent.click(screen.getByRole("checkbox", { name: "全选" }));
  expect(
    screen
      .getAllByRole("option")
      .every((card) => card.getAttribute("aria-selected") === "true")
  ).toBe(true);
  expect(confirm).not.toHaveBeenCalled();
  const footer = screen
    .getByRole("dialog")
    .querySelector<HTMLElement>('[data-picker-part="footer"]')!;
  await userEvent.click(within(footer).getByRole("button", { name: "关闭" }));
  expect(cancel).toHaveBeenCalledOnce();
  expect(confirm).not.toHaveBeenCalled();
});
it("UT-FE-WB-020 uses the returned root ID, never a name lookup", async () => {
  const imported = { ...agent, id: "99", name: "Renamed on import" };
  vi.mocked(fetchPublishedAgentList).mockResolvedValue({
    success: true,
    message: "",
    data: [agent, imported],
  });
  const select = mount();
  await userEvent.click(screen.getByRole("tab", { name: "仓库" }));
  await userEvent.click(
    await screen.findByRole("option", { name: /Repository A/ })
  );
  expect(importAgentFromRepository).not.toHaveBeenCalled();
  await userEvent.click(
    await screen.findByRole("button", { name: "导入并选择" })
  );
  await waitFor(() => expect(fetchPublishedAgentList).toHaveBeenCalledOnce());
  expect(select).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "确认" }));
  await waitFor(() => expect(select).toHaveBeenCalledExactlyOnceWith(imported));
  expect(fetchRepositoryImportPrecheck).toHaveBeenCalledWith(20);
  expect(importAgentFromRepository).toHaveBeenCalledExactlyOnceWith(20);
});
it("UT-FE-WB-021 an imported unavailable Agent is not automatically selected", async () => {
  vi.mocked(fetchPublishedAgentList).mockResolvedValue({
    success: true,
    message: "",
    data: [{ ...agent, id: "99", is_available: false }],
  });
  const select = mount();
  await userEvent.click(screen.getByRole("tab", { name: "仓库" }));
  await userEvent.click(
    await screen.findByRole("option", { name: /Repository A/ })
  );
  await userEvent.click(
    await screen.findByRole("button", { name: "导入并选择" })
  );
  await waitFor(() => expect(fetchPublishedAgentList).toHaveBeenCalledOnce());
  expect(select).not.toHaveBeenCalled();
});

it.each(["use_existing", "rename"] as const)(
  "resolves a duplicate Skill with %s when the first precheck has no suggestion",
  async (action) => {
    const item = {
      type: "skill",
      key: "invoice",
      name: "Invoice Skill",
      available: false,
      reason_code: "skill_duplicate",
    } as const;
    const precheck = {
      agent_repository_id: 20,
      display_name: "Repository A",
      has_abnormal: true,
      available_count: 0,
      total_count: 1,
      percent: 0,
      items: [item],
    };
    const suggestedName = "Invoice Skill 副本 2";
    vi.mocked(fetchRepositoryImportPrecheck).mockResolvedValue(precheck);
    vi.mocked(fetchPublishedAgentList).mockResolvedValue({
      success: true,
      message: "",
      data: [{ ...agent, id: "99" }],
    });
    mount();
    await userEvent.click(screen.getByRole("tab", { name: "仓库" }));
    await userEvent.click(
      await screen.findByRole("option", { name: /Repository A/ })
    );
    const confirm = await screen.findByRole("button", { name: "导入并选择" });
    expect(confirm).toBeDisabled();
    expect(importAgentFromRepository).not.toHaveBeenCalled();
    if (action === "use_existing") {
      await userEvent.click(screen.getByLabelText("使用已有 Skill"));
    } else {
      vi.mocked(fetchRepositoryImportPrecheck).mockResolvedValue({
        ...precheck,
        items: [{ ...item, suggested_new_name: suggestedName }],
      });
      const precheckDialog = screen
        .getByText("导入预检")
        .closest('[role="dialog"]')!;
      await userEvent.click(
        within(precheckDialog as HTMLElement).getByRole("button", {
          name: /^刷\s*新$/,
        })
      );
      await waitFor(() =>
        expect(fetchRepositoryImportPrecheck).toHaveBeenCalledTimes(2)
      );
      expect(
        await screen.findByText(suggestedName, { exact: false })
      ).toBeVisible();
    }
    await userEvent.click(screen.getByRole("button", { name: "导入并选择" }));
    await waitFor(() =>
      expect(importAgentFromRepository).toHaveBeenCalledWith(20, [
        {
          skill_name: "Invoice Skill",
          action,
          ...(action === "rename" ? { new_name: suggestedName } : {}),
        },
      ])
    );
  }
);

it("UT-FE-WB-038 ignores a stale precheck after switching tabs", async () => {
  let resolvePrecheck!: (
    value: Awaited<ReturnType<typeof fetchRepositoryImportPrecheck>>
  ) => void;
  vi.mocked(fetchRepositoryImportPrecheck).mockReturnValue(
    new Promise((resolve) => {
      resolvePrecheck = resolve;
    })
  );
  mount();
  await userEvent.click(screen.getByRole("tab", { name: "仓库" }));
  await userEvent.click(
    await screen.findByRole("option", { name: /Repository A/ })
  );
  await userEvent.click(screen.getByRole("tab", { name: "我的" }));
  resolvePrecheck({
    agent_repository_id: 20,
    display_name: "Repository A",
    has_abnormal: false,
    available_count: 0,
    total_count: 0,
    percent: 100,
    items: [],
  });
  await waitFor(() =>
    expect(screen.queryByText("导入预检")).not.toBeInTheDocument()
  );
  expect(importAgentFromRepository).not.toHaveBeenCalled();
});

it("reopening restores committed agents and clears unsaved search and pagination", async () => {
  const client = new QueryClient();
  const agents = Array.from({ length: 11 }, (_, i) => ({
    ...agent,
    id: String(8 + i),
    name: i ? `Agent ${i}` : "Agent A",
  }));
  const ids = ["8"];
  const confirm = vi.fn();
  const view = (open: boolean) => (
    <QueryClientProvider client={client}>
      <AgentPicker
        open={open}
        multiple
        agents={agents}
        selectedIds={ids}
        onSelect={vi.fn()}
        onCancel={vi.fn()}
        onConfirm={confirm}
      />
    </QueryClientProvider>
  );
  const { rerender } = render(view(true));
  await userEvent.click(screen.getByRole("button", { name: "2" }));
  await userEvent.click(screen.getByRole("option", { name: /Agent 10/ }));
  await userEvent.type(
    screen.getByPlaceholderText("搜索智能体名称或描述"),
    "Agent 10"
  );
  rerender(view(false));
  rerender(view(true));
  expect(screen.getByPlaceholderText("搜索智能体名称或描述")).toHaveValue("");
  await waitFor(() =>
    expect(screen.getByRole("option", { name: "Agent A" })).toHaveAttribute(
      "aria-selected",
      "true"
    )
  );
  expect(screen.getAllByRole("option")).toHaveLength(10);
  await userEvent.click(screen.getByRole("button", { name: "确认" }));
  expect(confirm.mock.calls[0][0].map((item: Agent) => item.id)).toEqual(["8"]);
});

it("shared card keyboard and checkbox select once; repository bulk selection stays disabled", async () => {
  mount();
  const card = screen.getByRole("option", { name: "Agent A" });
  fireEvent.keyDown(card, { key: "Enter" });
  expect(card).toHaveAttribute("aria-selected", "true");
  expect(screen.getByRole("checkbox", { name: "全选" })).toHaveAttribute(
    "aria-checked",
    "true"
  );
  await userEvent.click(screen.getByRole("checkbox", { name: "Agent A" }));
  expect(card).toHaveAttribute("aria-selected", "false");
  fireEvent.keyDown(card, { key: " " });
  expect(card).toHaveAttribute("aria-selected", "true");
  await userEvent.click(screen.getByRole("tab", { name: "仓库" }));
  const listing = await screen.findByRole("option", { name: "Repository A" });
  expect(listing).toHaveAttribute("data-resource-agent-card");
  expect(screen.getByRole("checkbox", { name: "全选" })).toBeDisabled();
  expect(importAgentFromRepository).not.toHaveBeenCalled();
});

it("repository page_size follows the shared 10/20/50 selector", async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentPicker
        open
        agents={[agent]}
        onSelect={vi.fn()}
        onCancel={vi.fn()}
      />
    </QueryClientProvider>
  );
  await userEvent.click(screen.getByRole("tab", { name: "仓库" }));
  await waitFor(() =>
    expect(fetchAgentRepositoryListings).toHaveBeenLastCalledWith(
      expect.objectContaining({ page_size: 10 })
    )
  );
  for (const size of [20, 50]) {
    await userEvent.click(screen.getByRole("combobox"));
    await userEvent.click(screen.getByText(`${size} 条/页`, { exact: true }));
    await waitFor(() =>
      expect(fetchAgentRepositoryListings).toHaveBeenLastCalledWith(
        expect.objectContaining({ page_size: size })
      )
    );
  }
});

beforeEach(async () => {
  await i18n.use(initReactI18next).init({
    lng: "zh",
    defaultNS: "common",
    keySeparator: false,
    resources: { zh: { common: zh } },
    interpolation: { escapeValue: false },
  });
});

it("loads owned candidates only on opening and restores delayed selected IDs", async () => {
  let finish!: (
    value: Awaited<ReturnType<typeof fetchPublishedAgentList>>
  ) => void;
  vi.mocked(fetchPublishedAgentList).mockReturnValue(
    new Promise((resolve) => {
      finish = resolve;
    })
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const confirm = vi.fn();
  const props = {
    selectedIds: ["8"],
    multiple: true,
    onSelect: vi.fn(),
    onCancel: vi.fn(),
    onConfirm: confirm,
  };
  const view = (open: boolean) => (
    <QueryClientProvider client={client}>
      <AgentPicker {...props} open={open} identity="lazy-test" />
    </QueryClientProvider>
  );
  const page = render(view(false));
  expect(fetchPublishedAgentList).not.toHaveBeenCalled();
  page.rerender(view(true));
  await waitFor(() => expect(fetchPublishedAgentList).toHaveBeenCalledOnce());
  finish({ success: true, data: [agent], message: "" });
  const option = await screen.findByRole("option", { name: /Agent A/ });
  await waitFor(() => expect(option).toHaveAttribute("aria-selected", "true"));
  await userEvent.click(screen.getByRole("button", { name: "确认" }));
  expect(confirm).toHaveBeenCalledWith([agent]);
  page.rerender(view(false));
  page.rerender(view(true));
  expect(fetchPublishedAgentList).toHaveBeenCalledOnce();
  client.clear();
});
