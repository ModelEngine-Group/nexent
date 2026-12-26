// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
vi.mock("@assistant-ui/react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@assistant-ui/react")>()),
  useAuiState: (selector: (state: { message: { content: unknown[] } }) => unknown) =>
    selector({ message: { content: [] } }),
}));
vi.mock("../../app/[locale]/newchat/ui/sources-panel-context", () => ({
  useSourcesPanelActions: () => ({ open: vi.fn() }),
}));
vi.mock("@/hooks/agent/useToolDisplayNames", () => ({
  useToolDisplayNames: () => (name: string) => name,
}));
import { ToolFallback } from "../../app/[locale]/newchat/ui/tool-fallback";
it.each([true, false])(
  "uses the common tool card for isError=%s even after a completed run",
  (isError) => {
    render(
      <ToolFallback
        {...({
          toolName: "mcp",
          toolCallId: "id",
          args: {},
          argsText: "{}",
          result: "Exact result",
          isError,
          status: { type: "complete" },
        } as any)}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Used tool: mcp" }));
    expect(screen.getAllByText("Exact result")).toHaveLength(1);
    if (isError) {
      expect(screen.getByText("Error:")).toBeVisible();
      expect(screen.queryByText("Result:")).toBeNull();
    } else {
      expect(screen.queryByText("Error:")).toBeNull();
      expect(screen.getByText("Result:")).toBeVisible();
    }
  }
);

it("keeps partial output and a distinct error in their own sections", () => {
  render(
    <ToolFallback
      {...({
        toolName: "upload_to_s3",
        toolCallId: "id",
        args: {},
        argsText: "{}",
        result: "  before failure\n",
        isError: true,
        status: { type: "incomplete", reason: "error", error: "Upload failed" },
      } as any)}
    />
  );
  fireEvent.click(
    screen.getByRole("button", { name: "Used tool: upload_to_s3" })
  );
  expect(screen.getByText("Result:").nextSibling?.textContent).toBe(
    "  before failure\n"
  );
  expect(screen.getByText("Error:").nextSibling).toHaveTextContent(
    "Upload failed"
  );
});

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

it.each([
  ["running", undefined, "memoryRetrieving"],
  ["complete", "Found 3 relevant memories:\nprivate detail", "memoryRetrieved"],
  ["complete", "No relevant memories found.", "memoryEmpty"],
  ["complete", "Vector memory unavailable. Continuing with other available context.", "memoryUnavailable"],
  ["complete", "Memory search failed: provider", "memoryFailed"],
  ["incomplete", undefined, "memoryFailed"],
  ["cancelled", undefined, "memoryCancelled"],
])("shows memory status %s for %s", (state, result, key) => {
  render(
    <ToolFallback
      {...({
        toolName: "search_memory",
        toolCallId: "memory",
        args: {},
        argsText: "{}",
        result,
        status: state === "cancelled"
          ? { type: "incomplete", reason: "cancelled" }
          : { type: state },
      } as React.ComponentProps<typeof ToolFallback>)}
    />
  );
  const trigger = screen.getByRole("button", { name: "chatStreamHandler." + key });
  expect(screen.queryByText(/private detail/)).toBeNull();
  if (result?.includes("private detail")) {
    fireEvent.click(trigger);
    expect(screen.getByText(/private detail/)).toBeVisible();
  }
});
