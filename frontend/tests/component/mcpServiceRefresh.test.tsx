// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import {
  McpHealthStatus,
  McpServiceStatus,
  McpSource,
  McpTransportType,
} from "@/const/mcpTools";
import type { McpServiceItem } from "@/types/mcpTools";

const mocks = vi.hoisted(() => ({
  refreshMcpToolCount: vi.fn(),
  listMcpRuntimeTools: vi.fn(),
  updateToolList: vi.fn(),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/services/mcpToolsService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/mcpToolsService")>()),
  refreshMcpToolCount: mocks.refreshMcpToolCount,
  listMcpRuntimeTools: mocks.listMcpRuntimeTools,
}));
vi.mock("@/services/mcpService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/mcpService")>()),
  updateToolList: mocks.updateToolList,
}));
vi.mock("@/hooks/mcpTools/useRefreshToolListWithToast", () => ({
  refreshToolListWithToast: vi.fn(),
}));

import { useMcpServiceDetail } from "@/hooks/mcpTools/useMcpServiceDetail";

const service: McpServiceItem = {
  mcpId: 15,
  name: "tool-desc-e2e-svc",
  description: "",
  source: McpSource.LOCAL,
  enabled: McpServiceStatus.ENABLED,
  updatedAt: "",
  createTime: "",
  tags: [],
  transportType: McpTransportType.HTTP,
  serverUrl: "http://example.test/mcp",
  tools: [],
  healthStatus: McpHealthStatus.HEALTHY,
};

function wrapper({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      <App>{children}</App>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.refreshMcpToolCount.mockResolvedValue({ success: true, data: null });
  mocks.updateToolList.mockResolvedValue({ success: true, data: null });
  mocks.listMcpRuntimeTools.mockResolvedValue({ success: true, data: [] });
});

it("registers newly discovered tools during a connection-test refresh", async () => {
  const { result } = renderHook(
    () => useMcpServiceDetail({ selectedService: service, onClose: vi.fn() }),
    { wrapper }
  );
  await waitFor(() => expect(result.current.draft).not.toBeNull());

  await act(async () => {
    await result.current.refreshTools();
  });

  expect(mocks.refreshMcpToolCount).toHaveBeenCalledExactlyOnceWith(15);
  expect(mocks.updateToolList).toHaveBeenCalledExactlyOnceWith();
  expect(mocks.listMcpRuntimeTools).toHaveBeenCalledExactlyOnceWith(15);
  expect(mocks.refreshMcpToolCount.mock.invocationCallOrder[0]).toBeLessThan(
    mocks.updateToolList.mock.invocationCallOrder[0]
  );
  expect(mocks.updateToolList.mock.invocationCallOrder[0]).toBeLessThan(
    mocks.listMcpRuntimeTools.mock.invocationCallOrder[0]
  );
});
