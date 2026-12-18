// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/app/i18n", () => ({ default: { language: "zh" } }));
vi.mock("@/services/agentConfigService", () => ({
  updateToolDisplayText: vi.fn(),
}));

import { getToolDisplayText, getToolDisplayLocale } from "@/lib/utils";
import { InlineTextEdit } from "@/components/common/InlineTextEdit";
import McpToolListModal from "@/components/mcp/McpToolListModal";
import { updateToolDisplayText } from "@/services/agentConfigService";
import type { McpTool } from "@/types/agentConfig";

const mockedUpdate = vi.mocked(updateToolDisplayText);

function wrapper({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      <App>{children}</App>
    </QueryClientProvider>
  );
}

describe("getToolDisplayText unified entry", () => {
  const tool = {
    name: "read_file",
    description: "Read a workspace file",
    display_text: {
      zh: { display_name: "读取文件", display_description: "读取工作区文件" },
      en: { display_name: "Read File", display_description: "Read a file" },
    },
  };

  it("returns the zh pack for Chinese locale", () => {
    expect(getToolDisplayText(tool, "zh")).toEqual({
      name: "读取文件",
      description: "读取工作区文件",
    });
  });

  it("returns the en pack for English locale", () => {
    expect(getToolDisplayText(tool, "en")).toEqual({
      name: "Read File",
      description: "Read a file",
    });
  });

  it("maps zh-CN to the zh pack", () => {
    expect(getToolDisplayLocale("zh-CN")).toBe("zh");
    expect(getToolDisplayText(tool, "zh-CN").name).toBe("读取文件");
  });

  it("falls back to raw name and English description when fields are null", () => {
    const partial = {
      name: "read_file",
      description: "Read a workspace file",
      display_text: { zh: { display_name: null, display_description: null } },
    };
    expect(getToolDisplayText(partial, "zh")).toEqual({
      name: "read_file",
      description: "Read a workspace file",
    });
  });

  it("falls back when no display_text pack exists", () => {
    expect(getToolDisplayText({ name: "x", description: "d" }, "zh")).toEqual({
      name: "x",
      description: "d",
    });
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
        maxLength={100}
        ariaLabel="name"
        onSave={vi.fn()}
      />,
      { wrapper }
    );
    fireEvent.click(screen.getByRole("button", { name: "name" }));
    expect((screen.getByLabelText("name") as HTMLInputElement).maxLength).toBe(100);
  });

  it("passes whitespace-only input to onSave so the backend clears it", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <InlineTextEdit value="旧名称" editable ariaLabel="name" onSave={onSave} />,
      { wrapper }
    );
    fireEvent.click(screen.getByRole("button", { name: "name" }));
    fireEvent.change(screen.getByLabelText("name"), { target: { value: "   " } });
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
      screen.getByRole("button", { name: "mcpConfig.toolsList.button.collapse" })
    );
    expect(screen.getByText(`${"字".repeat(100)}...`)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "description" }));
    expect(
      (screen.getByLabelText("description") as HTMLTextAreaElement).value
    ).toBe(long);
  });
});

describe("McpToolListModal display text editing", () => {
  beforeEach(() => vi.clearAllMocks());

  const editableTool: McpTool = {
    name: "search",
    description: "Search docs",
    tool_id: 7,
    display_text_editable: true,
    display_text: {
      zh: { display_name: "搜索", display_description: "搜索文档" },
      en: { display_name: "Search", display_description: "Search docs" },
    },
  };

  it("shows Chinese display text and an edit entry for editable tools", () => {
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
    expect(screen.getByText("搜索")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "mcpConfig.toolsList.column.name" })
    ).toBeInTheDocument();
  });

  it("keeps expand/collapse for long editable descriptions", () => {
    const long = "描述".repeat(80);
    render(
      <McpToolListModal
        open
        onCancel={vi.fn()}
        loading={false}
        tools={[
          {
            ...editableTool,
            display_text: {
              zh: { display_name: "搜索", display_description: long },
              en: { display_name: "Search", display_description: long },
            },
          },
        ]}
        serverName="svc"
      />,
      { wrapper }
    );
    fireEvent.click(
      screen.getByRole("button", { name: "mcpConfig.toolsList.button.expand" })
    );
    expect(screen.getByText(long)).toBeInTheDocument();
  });

  it("offers no edit entry for read-only tools", () => {
    render(
      <McpToolListModal
        open
        onCancel={vi.fn()}
        loading={false}
        tools={[{ ...editableTool, display_text_editable: false }]}
        serverName="svc"
      />,
      { wrapper }
    );
    expect(
      screen.queryByRole("button", { name: "mcpConfig.toolsList.column.name" })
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
      screen.getByRole("button", { name: "mcpConfig.toolsList.column.name" })
    ).toBeDisabled();
  });

  it("persists an edited name and updates the row inline", async () => {
    mockedUpdate.mockResolvedValue({
      success: true,
      data: {
        zh: { display_name: "新搜索", display_description: "搜索文档" },
        en: { display_name: "Search", display_description: "Search docs" },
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
      screen.getByRole("button", { name: "mcpConfig.toolsList.column.name" })
    );
    const input = screen.getByLabelText("mcpConfig.toolsList.column.name");
    fireEvent.change(input, { target: { value: "新搜索" } });
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(mockedUpdate).toHaveBeenCalled());
    expect(mockedUpdate.mock.calls[0][0]).toMatchObject({
      tool_id: 7,
      locale: "zh",
      display_name: "新搜索",
    });
    expect(mockedUpdate.mock.calls[0][0]).not.toHaveProperty("display_description");
    await waitFor(() => expect(screen.getByText("新搜索")).toBeInTheDocument());
  });

  it("persists an edited description without submitting the name", async () => {
    mockedUpdate.mockResolvedValue({
      success: true,
      data: {
        zh: { display_name: "搜索", display_description: "新描述" },
        en: { display_name: "Search", display_description: "Search docs" },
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
      screen.getByRole("button", { name: "mcpConfig.toolsList.column.description" })
    );
    const input = screen.getByLabelText("mcpConfig.toolsList.column.description");
    fireEvent.change(input, { target: { value: "新描述" } });
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(mockedUpdate).toHaveBeenCalled());
    expect(mockedUpdate.mock.calls[0][0]).toMatchObject({
      tool_id: 7,
      locale: "zh",
      display_description: "新描述",
    });
    expect(mockedUpdate.mock.calls[0][0]).not.toHaveProperty("display_name");
  });
});
