// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import AgentListCard, {
  formatAgentListDate,
} from "../../app/[locale]/agents/components/agent-list-card";
import type { Agent } from "@/types/agentConfig";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { date?: string }) => {
      const translations: Record<string, string> = {
        "agentConfig.list.configure": "配置",
        "agentConfig.list.publish": "发布",
        "agentConfig.list.online": "已上线",
        "agentConfig.list.offline": "未上线",
        "agentRepository.tag.marketing": "营销",
        "agentRepository.tag.customerService": "客服",
        "agentRepository.card.noDescription": "暂无描述",
      };
      if (key === "agentConfig.list.updatedAt") return `更新于${options?.date}`;
      if (key === "agentConfig.list.createdAt") return `创建于${options?.date}`;
      return translations[key] ?? key;
    },
  }),
}));

vi.mock("@/app/[locale]/agents/components/agent-avatar", () => ({
  default: () => <div data-testid="agent-avatar" />,
}));

vi.mock("../../app/[locale]/agents/components/agent-config-actions", () => ({
  default: function MockAgentConfigActions({
    agentId,
    onManageVersions,
  }: {
    agentId: number;
    onManageVersions: (agentId: number) => void;
  }) {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>
          更多
        </button>
        {open && (
          <>
            <button type="button" onClick={() => onManageVersions(agentId)}>
              版本管理
            </button>
          </>
        )}
      </>
    );
  },
}));

const agent = {
  id: "42",
  name: "health_agent",
  display_name: "健康小助手",
  description: "一个专业、全面的健康咨询智能体",
  tags: ["医疗"],
  create_time: "2026-01-23T12:00:00",
} as Agent;

describe("AgentListCard", () => {
  it("renders the measured card structure and data-backed metadata", () => {
    const { container } = render(
      <AgentListCard
        agent={agent}
        onOpen={vi.fn()}
        onManageVersions={vi.fn()}
      />
    );

    expect(container.querySelector("article")).toHaveClass(
      "h-[180px]",
      "rounded-lg",
      "px-6",
      "py-4"
    );
    expect(screen.getByText("健康小助手")).toHaveClass(
      "text-[16px]",
      "leading-6"
    );
    expect(screen.getByText("医疗").closest(".ant-tag")).toHaveClass(
      "!h-[22px]",
      "!rounded-base"
    );
    expect(screen.getByText("一个专业、全面的健康咨询智能体")).toHaveClass(
      "text-[12px]",
      "leading-5",
      "line-clamp-2"
    );
    expect(screen.getByText("创建于2026-01-23")).toBeInTheDocument();
    expect(screen.getByText("未上线")).toBeInTheDocument();
    expect(screen.getByTestId("agent-card-footer")).toHaveClass(
      "w-full",
      "justify-between"
    );
    expect(screen.getByTestId("agent-card-date")).toHaveClass("flex-1");
    expect(screen.getByTestId("agent-card-status")).toHaveClass("shrink-0");
  });

  it.each([
    ["Release 2", "Release 2"],
    [null, "V2"],
    ["   ", "V2"],
  ])(
    "shows the published version for version name %j",
    (versionName, label) => {
      render(
        <AgentListCard
          agent={{
            ...agent,
            current_version_no: 2,
            version_label: versionName,
          }}
          onOpen={vi.fn()}
          onManageVersions={vi.fn()}
        />
      );

      expect(screen.getByTestId("agent-card-body")).toHaveTextContent(label);
    }
  );

  it("omits the version on an unpublished Agent and keeps its availability warning", () => {
    render(
      <AgentListCard
        agent={{
          ...agent,
          current_version_no: 0,
          version_label: "Old release",
          is_available: false,
        }}
        onOpen={vi.fn()}
        onManageVersions={vi.fn()}
      />
    );

    expect(screen.queryByText("Old release")).not.toBeInTheDocument();
    expect(screen.queryByText("V0")).not.toBeInTheDocument();
    expect(
      screen.getByText("mcpConfig.status.unavailable")
    ).toBeInTheDocument();
  });

  it.each([
    ["marketing", "营销"],
    ["customer_service", "客服"],
    ["database", "database"],
  ])("renders tag %s using its display label %s", (rawTag, displayLabel) => {
    render(
      <AgentListCard
        agent={{ ...agent, tags: [rawTag] }}
        onOpen={vi.fn()}
        onManageVersions={vi.fn()}
      />
    );
    expect(screen.getByText(displayLabel)).toBeInTheDocument();
    if (rawTag !== displayLabel) {
      expect(
        screen.queryByText(rawTag, { exact: true })
      ).not.toBeInTheDocument();
    }
  });

  it("opens configuration from the card and keeps version actions in the menu", () => {
    const onOpen = vi.fn();
    const onManageVersions = vi.fn();
    render(
      <AgentListCard
        agent={agent}
        onOpen={onOpen}
        onManageVersions={onManageVersions}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "健康小助手" }));
    fireEvent.click(screen.getByRole("button", { name: "更多" }));
    fireEvent.click(screen.getByRole("button", { name: "版本管理" }));
    expect(onOpen).toHaveBeenCalledWith(agent);
    expect(onManageVersions).toHaveBeenCalledWith(42);
  });

  it("shows up to three distinct tags and identifies the remaining tags", () => {
    const { rerender } = render(
      <AgentListCard
        agent={{
          ...agent,
          tags: ["marketing", "营销", "customer_service", "研发", "金融", "教育", "金融"],
        }}
        onOpen={vi.fn()}
        onManageVersions={vi.fn()}
      />
    );

    for (const label of ["营销", "客服", "研发"]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    expect(screen.getByText("+2")).toHaveAttribute("title", "金融, 教育");
    expect(screen.queryByText("金融")).not.toBeInTheDocument();

    rerender(
      <AgentListCard
        agent={{ ...agent, tags: ["marketing", "营销", "customer_service", "研发"] }}
        onOpen={vi.fn()}
        onManageVersions={vi.fn()}
      />
    );
    expect(screen.queryByText(/^\+\d+$/)).not.toBeInTheDocument();
  });

  it("omits publication shortcuts for a read-only Agent", () => {
    render(
      <AgentListCard
        agent={{ ...agent, permission: "READ_ONLY" } as Agent}
        onOpen={vi.fn()}
        onManageVersions={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "更多" }));
    expect(screen.queryByRole("button", { name: "发布" })).toBeNull();
  });

  it("prefers an update timestamp without inventing one", () => {
    expect(formatAgentListDate(agent)).toEqual({
      date: "2026-01-23",
      isUpdate: false,
    });
    expect(
      formatAgentListDate({
        ...agent,
        update_time: "2026-02-04T09:30:00",
      })
    ).toEqual({ date: "2026-02-04", isUpdate: true });
    expect(
      formatAgentListDate({ ...agent, create_time: undefined })
    ).toBeNull();
  });

  it("recovers a tag from a stringified array payload without throwing", () => {
    render(
      <AgentListCard
        agent={{ ...agent, tags: "['医疗', '健康']" as unknown as string[] }}
        onOpen={vi.fn()}
        onManageVersions={vi.fn()}
      />
    );

    expect(screen.getByText("医疗")).toBeInTheDocument();
  });
});
