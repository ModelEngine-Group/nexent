// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
} from "@testing-library/react";
import { App } from "antd";
import i18n from "i18next";
import type { ReactNode } from "react";
import { initReactI18next } from "react-i18next";
import { afterEach, beforeAll, expect, test, vi } from "vitest";
import { AgentToolCapability } from "@/app/agents/[agentId]/components/agent-capability";
import {
  McpHealthStatus,
  McpServiceStatus,
  McpSource,
  McpTransportType,
} from "@/const/mcpTools";
import { useMcpServiceDetail } from "@/hooks/mcpTools/useMcpServiceDetail";
import { useMcpServiceToggle } from "@/hooks/mcpTools/useMcpServiceToggle";
import { useMcpConfig } from "@/hooks/useMcpConfig";
import { getMcpAddErrorMessage } from "@/lib/mcpTools";
import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";
import { ApiError } from "@/services/api";
import { checkMcpServerHealth, uploadMcpImage } from "@/services/mcpService";

vi.mock("@/lib/logger", () => ({
  default: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), debug: vi.fn() },
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({}),
  useParams: () => ({ locale: "zh" }),
}));
vi.mock("@/stores/agentStore", () => ({ useAgentStore: () => 1 }));
vi.mock("@/hooks/agent/useAgentReadOnly", () => ({
  useAgentReadOnly: () => false,
}));
vi.mock("@/hooks/agent/useToolList", () => ({
  useToolList: () => ({ invalidate: vi.fn() }),
}));
vi.mock("@/components/resource-picker/ToolDrawer", () => ({
  ToolDrawer: () => null,
}));
vi.mock("@/components/resource-picker/SkillDrawer", () => ({
  SkillDrawer: () => null,
}));
vi.mock("@/components/skill/SkillBuildModal", () => ({ default: () => null }));
vi.mock("@/app/agents/[agentId]/components/capability/McpConfigModal", () => ({
  default: () => null,
}));
vi.mock("@/app/agents/[agentId]/components/capability/ToolManagement", () => ({
  default: () => null,
}));
vi.mock(
  "@/app/agents/[agentId]/components/capability/SelectedSkillManagement",
  () => ({ default: () => null })
);

const service = {
  mcpId: 7,
  name: "sample",
  description: "",
  source: McpSource.LOCAL,
  enabled: McpServiceStatus.DISABLED,
  updatedAt: "",
  createTime: "",
  tags: [],
  transportType: McpTransportType.HTTP,
  serverUrl: "https://example.test/mcp",
  tools: [],
  healthStatus: McpHealthStatus.UNCHECKED,
};

beforeAll(async () => {
  await i18n.use(initReactI18next).init({
    lng: "zh",
    defaultNS: "common",
    resources: { zh: { common: zh }, en: { common: en } },
  });
});

afterEach(() => vi.unstubAllGlobals());

function setup<T>(useHook: () => T) {
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <App>{children}</App>
    </QueryClientProvider>
  );
  return renderHook(useHook, { wrapper }).result;
}

function rejectRequest(message: string, status = 503) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ message }, { status }))
  );
}

test("the Agent refresh does not report success after a failed MCP scan", async () => {
  rejectRequest("MCP connection timeout");
  render(
    <App>
      <AgentToolCapability />
    </App>
  );
  fireEvent.click(
    screen.getByRole("button", {
      name: zh["toolManagement.refresh.button.refresh"],
    })
  );
  expect(
    await screen.findByText(zh["mcpTools.add.error.connectionTimeout"])
  ).toBeVisible();
  expect(
    screen.queryByText(zh["toolManagement.message.refreshSuccess"])
  ).toBeNull();
});

test.each([
  ["MCP invalid address", "mcpTools.add.error.invalidAddress"],
  ["MCP connection timeout", "mcpTools.add.error.connectionTimeout"],
  ["MCP authentication failed", "mcpTools.add.error.authenticationFailed"],
  ["MCP connection refused", "mcpTools.add.error.connectionRefused"],
  [
    "MCP protocol or endpoint invalid",
    "mcpTools.add.error.protocolOrPathInvalid",
  ],
  ["MCP address unreachable", "mcpTools.add.error.connectionUnreachable"],
  ["MCP connection failed", "mcpTools.add.error.connectionFailed"],
] as const)(
  "the card and repository installation localize %s",
  async (message, key) => {
    rejectRequest(message);
    const health = await checkMcpServerHealth(7);
    expect(health.success).toBe(false);
    expect(health.message).toBe(zh[key]);
    const error = new ApiError(503, message);
    expect(getMcpAddErrorMessage(error, i18n.getFixedT("en"), "install")).toBe(
      en[key]
    );
  }
);

test.each(["runHealthCheck", "loadTools", "refreshTools", "save"] as const)(
  "the editor shows the MCP reason during %s",
  async (operation) => {
    rejectRequest("MCP connection timeout");
    const result = setup(() =>
      useMcpServiceDetail({ selectedService: service, onClose: vi.fn() })
    );
    await act(async () => {
      await result.current[operation]();
    });
    expect(
      screen.getByText(zh["mcpTools.add.error.connectionTimeout"])
    ).toBeVisible();
    expect(result.current.healthChecking).toBe(false);
    expect(result.current.loadingTools).toBe(false);
    expect(result.current.saving).toBe(false);
    if (operation === "runHealthCheck") {
      expect(result.current.draft?.healthStatus).toBe(
        McpHealthStatus.UNHEALTHY
      );
    }
  }
);

test("an enable failure shows the reason without starting a tool scan", async () => {
  rejectRequest("MCP endpoint not found");
  const result = setup(useMcpServiceToggle);
  await act(async () => {
    await expect(result.current.toggle(service)).rejects.toThrow(
      "MCP endpoint not found"
    );
  });
  expect(
    screen.getByText(zh["mcpTools.add.error.protocolOrPathInvalid"])
  ).toBeVisible();
  expect(result.current.isToggling(7)).toBe(false);
  expect(fetch).toHaveBeenCalledTimes(1);
});

test("a failed tool scan reports its own reason while the successful enable is preserved", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(Response.json({ status: "success" }))
      .mockResolvedValueOnce(
        Response.json({ detail: "MCP connection refused" }, { status: 503 })
      )
  );
  const result = setup(useMcpServiceToggle);
  await act(async () => {
    expect(await result.current.toggle(service)).toBe(McpServiceStatus.ENABLED);
  });
  expect(
    screen.getByText(zh["mcpTools.add.error.connectionRefused"])
  ).toBeVisible();
  expect(result.current.isRefreshing(7)).toBe(false);
  expect(fetch).toHaveBeenCalledTimes(2);
});

test("a healthy service still completes the check successfully", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        status: "success",
        data: { health_status: "healthy" },
      })
    )
  );
  const result = setup(() =>
    useMcpServiceDetail({ selectedService: service, onClose: vi.fn() })
  );
  await act(async () => {
    expect(await result.current.runHealthCheck()).toBe(true);
  });
  expect(screen.getByText(zh["mcpTools.service.healthOk"])).toBeVisible();
  expect(result.current.draft?.healthStatus).toBe(McpHealthStatus.HEALTHY);
});

test("agent settings retain the connection reason for every remote operation", async () => {
  rejectRequest("MCP address unreachable");
  const result = setup(() => useMcpConfig({ enabled: false }));
  const server = {
    mcp_id: 7,
    mcp_url: service.serverUrl,
    service_name: service.name,
    status: false,
    enabled: false,
  };
  await act(async () => {
    const config = result.current;
    for (const failure of [
      await config.handleAddServer(service.serverUrl, service.name),
      await config.handleUpdateServer(7, service.name, service.serverUrl),
      await config.handleViewTools(server),
      await config.handleCheckHealth(server),
    ]) {
      expect(failure.success).toBe(false);
      expect(failure.messageKey).toBe(
        "mcpTools.add.error.connectionUnreachable"
      );
    }
  });
});

test("a container upload failure retains the MCP error from the event stream", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async () =>
        new Response(
          'data: {"status":"error","detail":"MCP connection timeout"}\n\n'
        )
    )
  );
  const result = setup(() => useMcpConfig({ enabled: false }));
  await act(async () => {
    const upload = await result.current.handleUploadImage(
      new File([], "image.tar"),
      8090
    );
    expect(upload).toMatchObject({
      success: false,
      messageKey: "mcpTools.add.error.connectionTimeout",
    });
  });
});

test("does not expose unrecognized connection details or infer a timeout from a URL", async () => {
  rejectRequest("timeout at private-url?token=secret");
  expect((await checkMcpServerHealth(7)).message).toBe(
    zh["mcpService.message.cannotConnectToServer"]
  );
  expect(
    getMcpAddErrorMessage(
      new ApiError(503, "https://timeout.test/?token=secret"),
      i18n.t
    )
  ).toBe(zh["mcpTools.add.error.connectionFailed"]);
  expect(
    getMcpAddErrorMessage(new ApiError(500, "internal diagnostics"), i18n.t)
  ).toBe(zh["mcpTools.add.failed"]);
});

test.each([
  ["ETIMEDOUT", "mcpTools.add.error.connectionTimeout"],
  ["401 Unauthorized", "mcpTools.add.error.authenticationFailed"],
  ["ECONNREFUSED", "mcpTools.add.error.connectionRefused"],
  ["ENOTFOUND", "mcpTools.add.error.connectionUnreachable"],
  ["404 Not Found", "mcpTools.add.error.protocolOrPathInvalid"],
] as const)("retains legacy installation hints for %s", (message, key) => {
  const error = new ApiError(
    503,
    message + " at https://timeout.test/?token=secret"
  );
  expect(getMcpAddErrorMessage(error, i18n.t, "install")).toBe(zh[key]);
});

test.each([
  [500, "MCP connection timeout", "mcpTools.add.error.connectionTimeout"],
  [500, "internal diagnostics", "mcpService.message.uploadImageFailed"],
  [503, "Docker unavailable", "mcpService.message.dockerServiceUnavailable"],
] as const)(
  "non-streaming image upload handles %s %s",
  async (status, message, key) => {
    rejectRequest(message, status);
    const upload = await uploadMcpImage(new File([], "tools.tar"), 8090);
    expect(upload).toMatchObject({ success: false, message: zh[key] });
  }
);

test("preserves name conflicts in the editor", async () => {
  rejectRequest("MCP name already exists", 409);
  const result = setup(() =>
    useMcpServiceDetail({ selectedService: service, onClose: vi.fn() })
  );
  await act(async () => {
    expect(await result.current.save()).toBe(false);
  });
  expect(screen.getByText(zh["mcpTools.add.error.nameExists"])).toBeVisible();
});
