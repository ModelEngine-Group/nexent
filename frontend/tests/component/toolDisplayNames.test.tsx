// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import type { TFunction } from "i18next";
import { describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/app/i18n", () => ({ default: { language: "zh" } }));
vi.mock("@/services/agentConfigService", () => ({
  fetchTools: vi.fn().mockResolvedValue({
    success: true,
    data: [
      {
        id: "1",
        name: "knowledge_base_search",
        description: "Search",
        source: "local",
        is_available: true,
        initParams: [],
        display_text: { zh: { display_name: "知识库检索" } },
      },
    ],
  }),
  fetchManagedDisplayText: vi.fn().mockResolvedValue({
    parallel_executor: { zh: { display_name: "并行执行" } },
  }),
}));

import { useToolDisplayNames } from "@/hooks/agent/useToolDisplayNames";
import { trajectoryNodeName } from "@/app/observability/components/TrajectoryPresentation";
import type { TrajectoryNode } from "@/types/trajectory";

function wrapper({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      {children}
    </QueryClientProvider>
  );
}

const t = ((key: string) => key) as unknown as TFunction;

describe("useToolDisplayNames", () => {
  it("resolves registry and system-managed tools to Chinese display names", async () => {
    const { result } = renderHook(() => useToolDisplayNames(), { wrapper });
    await waitFor(() =>
      expect(result.current("parallel_executor")).toBe("并行执行")
    );
    expect(result.current("knowledge_base_search")).toBe("知识库检索");
    expect(result.current("unknown_tool")).toBe("unknown_tool");
  });
});

describe("trajectoryNodeName", () => {
  const toolNode = (name: string): TrajectoryNode =>
    ({ kind: "tool", name, attributes: {} }) as TrajectoryNode;

  it("uses the resolver for registry tool nodes", () => {
    expect(
      trajectoryNodeName(toolNode("knowledge_base_search"), t, () => "知识库检索")
    ).toBe("知识库检索");
  });

  it("keeps execution-node translation keys for code/python_interpreter", () => {
    expect(trajectoryNodeName(toolNode("code"), t, () => "ignored")).toBe(
      "trajectory.tools.code"
    );
    expect(
      trajectoryNodeName(toolNode("python_interpreter"), t, () => "ignored")
    ).toBe("trajectory.tools.python_interpreter");
  });

  it("falls back to the raw name without a resolver", () => {
    expect(trajectoryNodeName(toolNode("knowledge_base_search"), t)).toBe(
      "knowledge_base_search"
    );
  });
});
