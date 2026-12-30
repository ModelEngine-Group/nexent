// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import type { TFunction } from "i18next";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/app/i18n", () => ({ default: { language: "zh" } }));
vi.mock("@/services/agentConfigService", () => ({
  updateToolDescription: vi.fn(),
}));

import { getToolDescriptionLocale, resolveToolDescription } from "@/lib/utils";
import { resolveRepositoryMcpTools } from "@/lib/repositoryMcpDetail";
import { InlineTextEdit } from "@/components/common/InlineTextEdit";
import McpToolListModal from "@/components/mcp/McpToolListModal";
import { trajectoryNodeName } from "@/app/observability/components/TrajectoryPresentation";
import { updateToolDescription } from "@/services/agentConfigService";
import type { McpTool } from "@/types/agentConfig";
import type { TrajectoryNode } from "@/types/trajectory";

const mockedUpdate = vi.mocked(updateToolDescription);

function wrapper({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      <App>{children}</App>
    </QueryClientProvider>
  );
}

describe("resolveToolDescription", () => {
  const tool = {
    description: "Protocol description",
    description_zh: "中文描述",
    description_en: "English description",
  };

  it("prefers description_zh for Chinese locale", () => {
    expect(resolveToolDescription(tool, "zh")).toBe("中文描述");
    expect(resolveToolDescription(tool, "zh-CN")).toBe("中文描述");
  });

  it("prefers description_en for English locale", () => {
    expect(resolveToolDescription(tool, "en")).toBe("English description");
    expect(resolveToolDescription(tool, "en-US")).toBe("English description");
  });

  it("falls back through description then the other locale", () => {
    expect(resolveToolDescription({ description: "Legacy" }, "zh")).toBe(
      "Legacy"
    );
    expect(
      resolveToolDescription({ description_en: "Only English" }, "zh")
    ).toBe("Only English");
    expect(resolveToolDescription({ description_zh: "只有中文" }, "en")).toBe(
      "只有中文"
    );
    expect(
      resolveToolDescription(
        { description: "", description_zh: "", description_en: "Only English" },
        "zh"
      )
    ).toBe("Only English");
    expect(
      resolveToolDescription(
        {
          description: "Legacy",
          description_zh: "   ",
          description_en: null,
        },
        "zh"
      )
    ).toBe("Legacy");
    expect(
      resolveToolDescription(
        {
          description: "Legacy",
          description_zh: null,
          description_en: "   ",
        },
        "en"
      )
    ).toBe("Legacy");
    expect(
      resolveToolDescription(
        { description: "   ", description_zh: "", description_en: "   " },
        "en"
      )
    ).toBe("");
  });

  it("maps the active locale key", () => {
    expect(getToolDescriptionLocale("zh-CN")).toBe("zh");
    expect(getToolDescriptionLocale("en-US")).toBe("en");
  });
});

describe("resolveRepositoryMcpTools", () => {
  it("retains localized descriptions from registry snapshots", () => {
    const tools = resolveRepositoryMcpTools({
      registryJson: {
        tools: [
          {
            name: "order_lookup",
            description: "Protocol order lookup",
            description_zh: "人工中文订单查询",
            description_en: "Edited English order lookup",
          },
          {
            name: "localized_only",
            description: null,
            description_zh: "只有中文",
            description_en: null,
          },
          { name: "legacy", description: "Legacy protocol description" },
        ],
      },
      packages: [],
      remotes: [],
    });

    expect(tools).toEqual([
      {
        name: "order_lookup",
        description: "Protocol order lookup",
        description_zh: "人工中文订单查询",
        description_en: "Edited English order lookup",
      },
      {
        name: "localized_only",
        description: "",
        description_zh: "只有中文",
      },
      {
        name: "legacy",
        description: "Legacy protocol description",
      },
    ]);
    expect(resolveToolDescription(tools[0], "zh")).toBe("人工中文订单查询");
    expect(resolveToolDescription(tools[0], "en")).toBe(
      "Edited English order lookup"
    );
    expect(resolveToolDescription(tools[1], "zh")).toBe("只有中文");
  });
});

describe("InlineTextEdit", () => {
  beforeEach(() => vi.clearAllMocks());

  it("enters edit mode prefilled and saves the draft", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <InlineTextEdit
        value="旧名称"
        editable
        ariaLabel="name"
        onSave={onSave}
      />,
      { wrapper }
    );
    fireEvent.click(screen.getByRole("button", { name: "name" }));
    const input = screen.getByLabelText("name") as HTMLInputElement;
    expect(input.value).toBe("旧名称");
    fireEvent.change(input, { target: { value: "新名称" } });
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith("新名称"));
  });

  it("discards on Escape without calling onSave", () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <InlineTextEdit
        value="旧名称"
        editable
        ariaLabel="name"
        onSave={onSave}
      />,
      { wrapper }
    );
    fireEvent.click(screen.getByRole("button", { name: "name" }));
    const input = screen.getByLabelText("name");
    fireEvent.change(input, { target: { value: "草稿" } });
    fireEvent.keyDown(input, { key: "Escape" });
    expect(onSave).not.toHaveBeenCalled();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("keeps the draft and stays editing when save fails", async () => {
    const onSave = vi.fn().mockRejectedValue(new Error("boom"));
    render(
      <InlineTextEdit
        value="旧名称"
        editable
        ariaLabel="name"
        onSave={onSave}
      />,
      { wrapper }
    );
    fireEvent.click(screen.getByRole("button", { name: "name" }));
    const input = screen.getByLabelText("name") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "草稿" } });
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(onSave).toHaveBeenCalled());
    expect((screen.getByLabelText("name") as HTMLInputElement).value).toBe(
      "草稿"
    );
  });

  it("offers no edit entry when not editable", () => {
    render(<InlineTextEdit value="只读" ariaLabel="name" onSave={vi.fn()} />, {
      wrapper,
    });
    expect(screen.queryByRole("button", { name: "name" })).toBeNull();
  });

  it("disables the edit entry when disabled", () => {
    render(
      <InlineTextEdit
        value="未入库"
        editable
        disabled
        disabledReason="refresh"
        ariaLabel="name"
        onSave={vi.fn()}
      />,
      { wrapper }
    );
    expect(screen.getByRole("button", { name: "name" })).toBeDisabled();
  });

  it("enforces the contract maxLength on the input", () => {
    render(
      <InlineTextEdit
        value="旧名称"
        editable
        maxLength={2048}
        ariaLabel="name"
        onSave={vi.fn()}
      />,
      { wrapper }
    );
    fireEvent.click(screen.getByRole("button", { name: "name" }));
    expect((screen.getByLabelText("name") as HTMLInputElement).maxLength).toBe(
      2048
    );
  });

  it("passes whitespace-only input to onSave so the backend clears it", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <InlineTextEdit
        value="旧名称"
        editable
        ariaLabel="name"
        onSave={onSave}
      />,
      { wrapper }
    );
    fireEvent.click(screen.getByRole("button", { name: "name" }));
    fireEvent.change(screen.getByLabelText("name"), {
      target: { value: "   " },
    });
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith("   "));
  });

  it("truncates long read-mode text and toggles expand/collapse", () => {
    const long = "字".repeat(150);
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <InlineTextEdit
        value={long}
        editable
        multiline
        collapseLength={100}
        ariaLabel="description"
        onSave={onSave}
      />,
      { wrapper }
    );
    expect(screen.getByText(`${"字".repeat(100)}...`)).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "mcpConfig.toolsList.button.expand" })
    );
    expect(screen.getByText(long)).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", {
        name: "mcpConfig.toolsList.button.collapse",
      })
    );
    expect(screen.getByText(`${"字".repeat(100)}...`)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "description" }));
    expect(
      (screen.getByLabelText("description") as HTMLTextAreaElement).value
    ).toBe(long);
  });
});

describe("McpToolListModal description editing", () => {
  beforeEach(() => vi.clearAllMocks());

  const editableTool: McpTool = {
    name: "search",
    description: "Search docs",
    description_zh: "搜索文档",
    description_en: "Search docs",
    tool_id: 7,
    description_editable: true,
  };

  it("shows raw tool names and localized descriptions", () => {
    render(
      <McpToolListModal
        open
        onCancel={vi.fn()}
        loading={false}
        tools={[editableTool]}
        serverName="svc"
      />,
      { wrapper }
    );
    expect(screen.getByText("search")).toBeInTheDocument();
    expect(screen.getByText("搜索文档")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "mcpConfig.toolsList.column.name" })
    ).toBeNull();
  });

  it("offers description editing only for editable tools", () => {
    const { rerender } = render(
      <McpToolListModal
        open
        onCancel={vi.fn()}
        loading={false}
        tools={[editableTool]}
        serverName="svc"
      />,
      { wrapper }
    );
    expect(
      screen.getByRole("button", {
        name: "mcpConfig.toolsList.column.description",
      })
    ).toBeInTheDocument();

    rerender(
      <McpToolListModal
        open
        onCancel={vi.fn()}
        loading={false}
        tools={[{ ...editableTool, description_editable: false }]}
        serverName="svc"
      />
    );
    expect(
      screen.queryByRole("button", {
        name: "mcpConfig.toolsList.column.description",
      })
    ).toBeNull();
  });

  it("disables editing when the tool is not yet persisted", () => {
    render(
      <McpToolListModal
        open
        onCancel={vi.fn()}
        loading={false}
        tools={[{ ...editableTool, tool_id: null }]}
        serverName="svc"
      />,
      { wrapper }
    );
    expect(
      screen.getByRole("button", {
        name: "mcpConfig.toolsList.column.description",
      })
    ).toBeDisabled();
  });

  it("persists an edited description and updates the row inline", async () => {
    mockedUpdate.mockResolvedValue({
      success: true,
      data: {
        tool_id: 7,
        description: "Search docs",
        description_zh: "新描述",
        description_en: "Search docs",
        description_editable: true,
      },
      message: "",
    });
    render(
      <McpToolListModal
        open
        onCancel={vi.fn()}
        loading={false}
        tools={[editableTool]}
        serverName="svc"
      />,
      { wrapper }
    );
    fireEvent.click(
      screen.getByRole("button", {
        name: "mcpConfig.toolsList.column.description",
      })
    );
    const input = screen.getByLabelText(
      "mcpConfig.toolsList.column.description"
    ) as HTMLTextAreaElement;
    expect(input.maxLength).toBe(2048);
    fireEvent.change(input, { target: { value: "新描述" } });
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(mockedUpdate).toHaveBeenCalled());
    expect(mockedUpdate.mock.calls[0][0]).toEqual({
      tool_id: 7,
      locale: "zh",
      description: "新描述",
    });
    await waitFor(() => expect(screen.getByText("新描述")).toBeInTheDocument());
  });

  it("cancels only the description draft on Escape without closing the modal", () => {
    const onCancel = vi.fn();
    render(
      <McpToolListModal
        open
        onCancel={onCancel}
        loading={false}
        tools={[editableTool]}
        serverName="svc"
      />,
      { wrapper }
    );
    fireEvent.click(
      screen.getByRole("button", {
        name: "mcpConfig.toolsList.column.description",
      })
    );
    const input = screen.getByLabelText(
      "mcpConfig.toolsList.column.description"
    );
    fireEvent.change(input, { target: { value: "草稿" } });
    fireEvent.keyDown(input, { key: "Escape" });

    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByText("search")).toBeInTheDocument();
    expect(onCancel).not.toHaveBeenCalled();
  });
});

describe("trajectoryNodeName", () => {
  const toolNode = (name: string): TrajectoryNode =>
    ({ kind: "tool", name, attributes: {} }) as TrajectoryNode;
  const t = ((key: string) => key) as unknown as TFunction;

  it("keeps tool names raw", () => {
    expect(trajectoryNodeName(toolNode("knowledge_base_search"), t)).toBe(
      "knowledge_base_search"
    );
  });

  it("keeps execution-node translation keys for code/python_interpreter", () => {
    expect(trajectoryNodeName(toolNode("code"), t)).toBe(
      "trajectory.tools.code"
    );
    expect(trajectoryNodeName(toolNode("python_interpreter"), t)).toBe(
      "trajectory.tools.python_interpreter"
    );
  });
});
