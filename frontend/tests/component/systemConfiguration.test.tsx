// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";

import { SystemConfigPage } from "@/features/system-config/SystemConfigPage";
import zh from "@/public/locales/zh/common.json";
import type {
  SandboxNetworkAllowlist,
  SystemConfigurationItem,
  SystemConfigurationListResponse,
} from "@/types/systemConfiguration";

const state = vi.hoisted(() => ({
  list: vi.fn(),
  save: vi.fn(),
  readRules: vi.fn(),
  saveRules: vi.fn(),
}));

vi.mock("@/services/systemConfigurationService", () => ({
  listSystemConfigurations: (...args: unknown[]) => state.list(...args),
  saveSystemConfigurations: (...args: unknown[]) => state.save(...args),
  getSandboxNetworkAllowlist: (...args: unknown[]) => state.readRules(...args),
  saveSandboxNetworkAllowlist: (...args: unknown[]) => state.saveRules(...args),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, number>) => {
      if (key.startsWith("systemConfig.sandbox.")) {
        return String(zh[key as keyof typeof zh] ?? key).replace(
          /{{(\w+)}}/g,
          (_, name) => String(options?.[name])
        );
      }
      const templates: Record<string, string> = {
        "systemConfig.metric.managedValue": "{{count}}",
        "systemConfig.metric.groupsValue": "{{count}}",
        "systemConfig.metric.modifiedValue": "{{count}}",
      };
      return (templates[key] ?? key).replace(
        "{{count}}",
        String(options?.count ?? "")
      );
    },
  }),
}));

vi.mock("@/components/quota/PlatformQuotaPanel", () => ({
  PlatformQuotaPanel: () => <div>Platform quota panel</div>,
}));

vi.mock("@/components/system-config/ProjectConfigTab", () => ({
  default: () => <div>Project config panel</div>,
}));

const KEYS = [
  "MAX_TENANT_COUNT",
  "MAX_USERS_PER_TENANT",
  "MAX_GROUPS_PER_TENANT",
  "MAX_ADMINS_PER_TENANT",
  "MAX_KNOWLEDGE_BASES_PER_TENANT",
  "MAX_KNOWLEDGE_BASES_PER_USER",
  "MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER",
  "MAX_KNOWLEDGE_FILE_SIZE_MB",
  "MAX_CONVERSATION_TURNS",
  "MAX_CONVERSATIONS_PER_USER",
  "MAX_MCP_SERVICES_PER_TENANT",
  "MCP_REQUEST_TIMEOUT_SECONDS",
  "MAX_EVALUATION_SET_FILE_SIZE_MB",
  "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS",
  "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS",
  "LLM_INCLUDE_LOGPROBS",
  "MAX_SKILLS_PER_TENANT",
  "MAX_SKILL_UPLOAD_SIZE_MB",
];

function item(
  key: string,
  value: number | boolean = 100
): SystemConfigurationItem {
  const kind =
    key === "LLM_INCLUDE_LOGPROBS"
      ? "boolean"
      : key.includes("TIMEOUT")
        ? "number"
        : "integer";
  return {
    key,
    value,
    default_value: value,
    kind,
    group:
      key.includes("TIMEOUT") || key === "LLM_INCLUDE_LOGPROBS"
        ? "runtime"
        : key.includes("SIZE")
          ? "upload"
          : key.includes("TENANT") || key.includes("GROUP")
            ? "tenant"
            : "capacity",
    label_key: `systemConfig.param.${key}.label`,
    description_key: `systemConfig.param.${key}.desc`,
    unit_key: key.includes("TIMEOUT") ? "systemConfig.unit.second" : null,
    effect_key: "systemConfig.effect.nextRun",
    recommendation_available: false,
  };
}

function response(): SystemConfigurationListResponse {
  return { items: KEYS.map((key) => item(key)), total: 18 };
}

function renderPage(showParameters = true) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={client}>
      <App>
        <SystemConfigPage />
      </App>
    </QueryClientProvider>
  );
  if (showParameters) {
    fireEvent.click(
      screen.getByRole("tab", { name: "systemConfig.tabs.parameters" })
    );
  }
  return view;
}

function deferred() {
  let resolve!: (value: unknown) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const policy: SandboxNetworkAllowlist = {
  rules: [
    { type: "domain", address: "api.example.com", port: 443 },
    { type: "ip", address: "10.20.30.40", port: 8080 },
  ],
  network_mode: "restricted",
  desired_version: 3,
  applied_version: 3,
  status: "applied",
};

beforeEach(() => {
  state.readRules.mockReset().mockResolvedValue(policy);
  state.saveRules.mockReset();
  state.list.mockReset();
  state.save.mockReset();
  state.list.mockResolvedValue(response());
  state.save.mockImplementation(async (changes) => ({
    saved: true,
    notification: "published",
    items: Object.entries(changes as Record<string, number | boolean>).map(
      ([key, value]) => item(key, value)
    ),
  }));
});

test("renders the exact catalog as one table without decorative panels", async () => {
  renderPage(false);

  expect(await screen.findByText("Project config panel")).toBeInTheDocument();
  expect(
    screen.getByRole("heading", { name: "systemConfig.title", level: 1 })
  ).toBeInTheDocument();
  expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
    "systemConfig.title",
    "quota.platformOverview",
    "resourceDenylist.configurationTab",
    "systemConfig.tabs.parameters",
  ]);
  fireEvent.click(screen.getByRole("tab", { name: "quota.platformOverview" }));
  expect(screen.getByText("Platform quota panel")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "systemConfig.title" }));
  expect(screen.getByText("Project config panel")).toBeInTheDocument();
  fireEvent.click(
    screen.getByRole("tab", { name: "systemConfig.tabs.parameters" })
  );
  expect(
    await screen.findByTestId("config-row-MAX_TENANT_COUNT")
  ).toBeInTheDocument();
  expect(screen.getByText("systemConfig.subtitle")).toBeInTheDocument();
  expect(
    screen.queryByText("systemConfig.breadcrumb.ops")
  ).not.toBeInTheDocument();
  expect(screen.getByTestId("config-table")).toBeInTheDocument();
  expect(screen.getByTestId("config-content")).toHaveClass("w-full");
  expect(screen.getByRole("table")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getByText("沙箱可访问地址")).toBeInTheDocument();
  expect(screen.queryByTestId("config-summary")).not.toBeInTheDocument();
  expect(
    screen.queryByLabelText("systemConfig.searchLabel")
  ).not.toBeInTheDocument();
  expect(
    screen.getByRole("switch", { name: "systemConfig.onlyModified" })
  ).toBeInTheDocument();
  expect(screen.getByTestId("config-page")).toHaveClass(
    "bg-[var(--color-bg-5)]"
  );
  expect(screen.getByTestId("config-filter")).not.toHaveClass("border");
  expect(screen.getByTestId("config-filter")).not.toHaveClass("shadow-sm");
  expect(
    screen.queryByText("systemConfig.hotUpdateTag")
  ).not.toBeInTheDocument();
  expect(
    screen.getAllByRole("button", { name: /detail.openFor/ })
  ).toHaveLength(10);
  expect(
    within(screen.getByTestId("config-row-MAX_TENANT_COUNT")).queryByText(
      "MAX_TENANT_COUNT"
    )
  ).not.toBeInTheDocument();
  const firstRowCells = within(
    screen.getByTestId("config-row-MAX_TENANT_COUNT")
  ).getAllByRole("cell");
  expect(firstRowCells).toHaveLength(4);
  expect(screen.getByTestId("config-value-MAX_TENANT_COUNT")).toHaveClass(
    "items-center",
    "text-center"
  );
  expect(
    screen.getByRole("columnheader", { name: "systemConfig.table.value" })
  ).toHaveStyle({ textAlign: "center" });
  expect(
    within(firstRowCells[3]).getByRole("button", {
      name: /detail.openFor/,
    })
  ).toBeInTheDocument();
  expect(screen.getAllByTestId(/^config-row-/)).toHaveLength(10);
  expect(document.querySelector(".ant-table-bordered")).not.toBeNull();
  expect(screen.getByText("common.pagination.total")).toBeInTheDocument();
  expect(screen.queryByText("systemConfig.recommend")).not.toBeInTheDocument();
  expect(
    screen.queryByText("systemConfig.details.open")
  ).not.toBeInTheDocument();
  fireEvent.click(
    document.querySelector(".ant-pagination-next button") as HTMLButtonElement
  );
  expect(screen.getAllByTestId(/^config-row-/)).toHaveLength(8);
  expect(
    screen.getByTestId("config-row-MAX_MCP_SERVICES_PER_TENANT")
  ).toBeInTheDocument();
  fireEvent.change(
    screen.getByPlaceholderText("systemConfig.searchPlaceholder"),
    {
      target: { value: "MAX_TENANT_COUNT" },
    }
  );
  expect(screen.getAllByTestId(/^config-row-/)).toHaveLength(1);
});

function renderSandbox() {
  state.list.mockResolvedValue({ items: [item("MAX_TENANT_COUNT")], total: 1 });
  renderPage();
  fireEvent.click(
    screen.getByText("沙箱管理", { selector: ".ant-segmented-item-label" })
  );
}

test("keeps the independent sandbox editor available when filtering unsaved parameters", async () => {
  renderPage();
  const toggle = screen.getByRole("switch", {
    name: "systemConfig.onlyModified",
  });
  fireEvent.click(toggle);
  await waitFor(() =>
    expect(screen.queryAllByTestId(/^config-row-/)).toHaveLength(0)
  );
  fireEvent.click(screen.getByText("沙箱管理"));
  expect(
    screen.queryByRole("switch", { name: "systemConfig.onlyModified" })
  ).toBeNull();
  expect(await screen.findByText("共 2 条网络设置，已生效 2 条")).toBeVisible();
  expect(screen.queryByText(/已保存版本|已生效版本/)).toBeNull();
  fireEvent.click(screen.getByText("systemConfig.filter.all 18"));
  expect(
    screen.getByRole("switch", { name: "systemConfig.onlyModified" })
  ).toBeChecked();
});

test.each([
  ["restricted", "pending", null, "待生效"],
  ["restricted", "failed", null, "生效失败"],
  ["disabled", "inactive", null, "当前模式不使用白名单"],
  ["enabled", "inactive", null, "当前模式不使用白名单"],
  ["restricted", "applied", 2, "待生效"],
])(
  "does not count unconfirmed rules in %s / %s",
  async (mode, status, version, label) => {
    state.readRules.mockResolvedValue({
      ...policy,
      network_mode: mode,
      status,
      applied_version: version,
    });
    renderSandbox();
    expect(
      await screen.findByText("共 2 条网络设置，已生效 0 条")
    ).toBeVisible();
    expect(screen.getByText(String(label))).toBeVisible();
  }
);

async function openSandboxEditor() {
  renderSandbox();
  const configure = await screen.findByRole("button", { name: /配\s*置/ });
  await waitFor(() => expect(configure).toBeEnabled());
  fireEvent.click(configure);
  return within(await screen.findByRole("dialog"));
}

test("revalidates untouched saved addresses immediately when switching their types", async () => {
  const editor = await openSandboxEditor();
  const types = editor.getAllByRole("combobox", { name: "地址类型" });
  const [domain, ip] = editor.getAllByLabelText("地址");
  async function selectType(row: number, label: string) {
    fireEvent.mouseDown(types[row]);
    const list = document.getElementById(
      types[row].getAttribute("aria-controls")!
    );
    const dropdown = list!.closest(".ant-select-dropdown") as HTMLElement;
    fireEvent.click(
      within(dropdown).getByText(label, {
        selector: ".ant-select-item-option-content",
      })
    );
  }
  await selectType(0, "IP");
  expect(await editor.findByText("请输入正确的IP地址")).toBeVisible();
  expect(domain).toHaveValue("api.example.com");
  expect(ip).not.toHaveAttribute("aria-invalid", "true");
  await selectType(1, "域名");
  expect(await editor.findByText("请输入正确的域名地址")).toBeVisible();
  expect(ip).toHaveValue("10.20.30.40");
  await selectType(0, "域名");
  await waitFor(() =>
    expect(editor.queryByText("请输入正确的IP地址")).toBeNull()
  );
  expect(editor.getByText("请输入正确的域名地址")).toBeVisible();
  await selectType(1, "IP");
  await waitFor(() =>
    expect(editor.queryByText("请输入正确的域名地址")).toBeNull()
  );
  expect(state.saveRules).not.toHaveBeenCalled();
});

test("steps only the selected port within its bounds and saves it as a number", async () => {
  state.saveRules.mockResolvedValue(policy);
  const editor = await openSandboxEditor();
  const [first, second] = editor.getAllByRole("spinbutton", { name: "端口" });
  const step = (key: string) => fireEvent.keyDown(first, { key });
  step("ArrowUp");
  expect(first).toHaveValue("444");
  step("ArrowDown");
  expect(first).toHaveValue("443");
  fireEvent.change(first, { target: { value: "1" } });
  step("ArrowDown");
  expect(first).toHaveValue("1");
  fireEvent.change(first, { target: { value: "65535" } });
  step("ArrowUp");
  expect(first).toHaveValue("65535");
  step("ArrowDown");
  expect(first).toHaveValue("65534");
  expect(second).toHaveValue("8080");
  fireEvent.click(editor.getByText("保存白名单"));
  await waitFor(() =>
    expect(state.saveRules).toHaveBeenCalledWith(3, [
      { ...policy.rules[0], port: 65534 },
      policy.rules[1],
    ])
  );
});

test("validates each rule, discards invalid edits, and submits numeric ports only", async () => {
  state.saveRules.mockResolvedValue({
    ...policy,
    desired_version: 4,
    applied_version: null,
    status: "pending",
  });
  renderSandbox();
  const configure = await screen.findByRole("button", { name: /配\s*置/ });
  await waitFor(() => expect(configure).toBeEnabled());
  fireEvent.click(configure);
  const editor = within(await screen.findByRole("dialog"));
  const [domain, ip] = editor.getAllByLabelText("地址");
  const [port] = editor.getAllByLabelText("端口");
  fireEvent.change(domain, { target: { value: "bad" } });
  fireEvent.change(ip, { target: { value: "300.2.3.4" } });
  expect(await editor.findByText("请输入正确的域名地址")).toBeVisible();
  expect(await editor.findByText("请输入正确的IP地址")).toBeVisible();
  for (const value of ["", "0", "65536", "1.2", "abc"]) {
    fireEvent.change(port, { target: { value } });
    fireEvent.blur(port);
    expect(await editor.findByText("请输入正确的端口号")).toBeVisible();
    expect(port).toHaveValue(value);
  }
  fireEvent.click(editor.getByText("保存白名单"));
  await waitFor(() => expect(state.saveRules).not.toHaveBeenCalled());
  fireEvent.click(editor.getByText("common.cancel"));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  fireEvent.click(configure);
  const reopened = within(await screen.findByRole("dialog"));
  expect(reopened.getAllByLabelText("地址")[0]).toHaveValue("api.example.com");
  const ports = reopened.getAllByLabelText("端口");
  fireEvent.change(ports[0], { target: { value: "1" } });
  fireEvent.change(ports[1], { target: { value: "65535" } });
  fireEvent.click(reopened.getByText("保存白名单"));
  await waitFor(() =>
    expect(state.saveRules).toHaveBeenCalledWith(3, [
      { ...policy.rules[0], port: 1 },
      { ...policy.rules[1], port: 65535 },
    ])
  );
  expect(await screen.findByText("待生效")).toBeVisible();
  expect(screen.getByText("共 2 条网络设置，已生效 0 条")).toBeVisible();
});

test("allows editing rules independently of a failed initial parameter load", async () => {
  state.list.mockRejectedValue(new Error("catalog unavailable"));
  state.saveRules.mockResolvedValue({ ...policy, desired_version: 4 });
  renderPage();
  expect(await screen.findByText("catalog unavailable")).toBeVisible();
  expect(screen.queryByTestId("config-table")).toBeNull();
  fireEvent.click(
    within(screen.getByTestId("config-filter")).getByText("沙箱管理")
  );
  const configure = screen.getByRole("button", { name: /配\s*置/ });
  await waitFor(() => expect(configure).toBeEnabled());
  fireEvent.click(configure);
  const dialog = within(await screen.findByRole("dialog"));
  fireEvent.click(dialog.getByText("保存白名单"));
  await waitFor(() =>
    expect(state.saveRules).toHaveBeenCalledWith(3, policy.rules)
  );
});

test("rechecks an applied receipt and preserves the open draft", async () => {
  const editor = await openSandboxEditor();
  const input = editor.getAllByLabelText("地址")[0];
  fireEvent.change(input, { target: { value: "draft.example.org" } });
  state.readRules.mockResolvedValue({
    ...policy,
    status: "pending",
    applied_version: null,
  });
  expect(
    await screen.findByText("待生效", {}, { timeout: 7500 })
  ).toBeInTheDocument();
  expect(input).toHaveValue("draft.example.org");
  state.readRules.mockResolvedValue({
    ...policy,
    desired_version: 4,
    applied_version: 4,
  });
  fireEvent.click(screen.getByLabelText("systemConfig.refresh"));
  expect(
    await editor.findByText(zh["systemConfig.sandbox.changed"])
  ).toBeVisible();
  expect(input).toHaveValue("draft.example.org");
});

test("cancels a stale read and never reopens older rules after a successful save", async () => {
  const pending = deferred();
  const editor = await openSandboxEditor();
  state.readRules.mockReturnValueOnce(pending.promise);
  fireEvent.click(screen.getByLabelText("systemConfig.refresh"));
  await waitFor(() => expect(state.readRules).toHaveBeenCalledTimes(2));
  const signal = state.readRules.mock.calls[1][0] as AbortSignal;
  const updated = { ...policy.rules[0], address: "new.example.org" };
  state.saveRules.mockResolvedValue({
    ...policy,
    rules: [updated],
    desired_version: 4,
    applied_version: null,
    status: "pending",
  });
  fireEvent.click(editor.getByText("保存白名单"));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(signal.aborted).toBe(true);
  await act(async () => pending.resolve(policy));
  expect(await screen.findByText("共 1 条网络设置，已生效 0 条")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: /配\s*置/ }));
  const reopened = within(await screen.findByRole("dialog"));
  expect(reopened.getByLabelText("地址")).toHaveValue(updated.address);
});

test("keeps other parameters available when the allowlist response is incomplete", async () => {
  state.readRules.mockResolvedValue({ data: {} });
  renderPage();
  expect(await screen.findByText("无法加载沙箱可访问地址。")).toBeVisible();
  expect(screen.getByTestId("config-table")).toBeVisible();
  expect(screen.getByRole("button", { name: /^配\s*置$/ })).toBeDisabled();
  expect(screen.queryByText(/条网络设置/)).toBeNull();
});

test("refreshes the allowlist separately and shows no count on an initial read failure", async () => {
  state.readRules.mockRejectedValue(new Error("unavailable"));
  renderSandbox();
  expect(await screen.findByText("无法加载沙箱可访问地址。")).toBeVisible();
  expect(screen.queryByText(/条网络设置/)).toBeNull();
  state.readRules.mockResolvedValue({ ...policy, rules: [] });
  fireEvent.click(screen.getByRole("button", { name: "systemConfig.refresh" }));
  expect(await screen.findByText("共 0 条网络设置，已生效 0 条")).toBeVisible();
});

test("resizes system parameter columns with the keyboard", async () => {
  renderPage();
  await screen.findByTestId("config-table");

  const parameterResize = screen.getAllByRole("separator")[0];
  expect(parameterResize).toHaveAttribute("aria-valuenow", "340");
  fireEvent.keyDown(parameterResize, { key: "ArrowRight" });
  expect(parameterResize).toHaveAttribute("aria-valuenow", "356");
  fireEvent.keyDown(parameterResize, { key: "ArrowLeft" });
  expect(parameterResize).toHaveAttribute("aria-valuenow", "340");
});

test("shows the parameter key and metadata only in the detail modal", async () => {
  const baseline = item("MAX_TENANT_COUNT", 90);
  baseline.default_value = 100;
  state.list.mockResolvedValue({ items: [baseline], total: 1 });
  renderPage();

  const row = await screen.findByTestId("config-row-MAX_TENANT_COUNT");
  fireEvent.click(
    within(row).getByRole("button", { name: /systemConfig.detail.openFor/ })
  );

  expect(screen.getByRole("dialog")).toBeInTheDocument();
  const detail = await screen.findByTestId("config-detail-MAX_TENANT_COUNT");
  expect(detail).toHaveTextContent("systemConfig.detail.key");
  expect(detail).toHaveTextContent("MAX_TENANT_COUNT");
  expect(detail).toHaveTextContent("systemConfig.detail.defaultValue");
  expect(detail).toHaveTextContent("100");
  expect(detail).toHaveTextContent("systemConfig.detail.group");
  expect(detail).toHaveTextContent("systemConfig.detail.kind");
  expect(detail).toHaveTextContent("systemConfig.detail.effect");
  expect(detail).not.toHaveTextContent("systemConfig.hotUpdateTag");
});

test("shows the unsaved count only while drafts exist", async () => {
  renderPage();

  const input = await screen.findByLabelText(
    "systemConfig.param.MAX_TENANT_COUNT.label"
  );
  expect(screen.queryByTestId("config-save-bar")).not.toBeInTheDocument();
  fireEvent.change(input, { target: { value: "5" } });
  expect(screen.getByTestId("config-save-bar")).toHaveTextContent(
    "systemConfig.saveBar.count"
  );
  fireEvent.click(screen.getByRole("button", { name: /discard/ }));
  expect(screen.queryByTestId("config-save-bar")).not.toBeInTheDocument();
});

test("places the save bar inside the configuration content container", async () => {
  renderPage();

  const input = await screen.findByLabelText(
    "systemConfig.param.MAX_TENANT_COUNT.label"
  );
  fireEvent.change(input, { target: { value: "5" } });
  const saveBar = screen.getByTestId("config-save-bar");
  const filter = screen.getByTestId("config-filter");

  expect(saveBar.parentElement).toBe(filter.parentElement);
});

test("submits only changed keys and resets a field to its default", async () => {
  const baseline = item("MAX_TENANT_COUNT", 90);
  baseline.default_value = 100;
  state.list.mockResolvedValue({
    items: [baseline],
    total: 1,
  });
  state.save.mockResolvedValue({
    saved: true,
    notification: "degraded",
    items: [item("MAX_TENANT_COUNT", 100)],
  });
  renderPage();

  const input = await screen.findByLabelText(
    "systemConfig.param.MAX_TENANT_COUNT.label"
  );
  fireEvent.change(input, { target: { value: "95" } });
  fireEvent.click(
    within(await screen.findByTestId("config-row-MAX_TENANT_COUNT")).getByRole(
      "button",
      { name: /detail.openFor/ }
    )
  );
  fireEvent.click(
    await within(await screen.findByRole("dialog")).findByRole("button", {
      name: /resetDefaultFor/,
    })
  );
  fireEvent.click(screen.getByRole("button", { name: /saveBar.action/ }));
  fireEvent.click(
    await screen.findByRole("button", { name: "systemConfig.save.confirm" })
  );

  await waitFor(() =>
    expect(state.save).toHaveBeenCalledWith({ MAX_TENANT_COUNT: 100 })
  );
});

test("preserves edits made while save is pending", async () => {
  const pending = deferred();
  state.save.mockReturnValue(pending.promise);
  renderPage();

  const input = await screen.findByLabelText(
    "systemConfig.param.MAX_TENANT_COUNT.label"
  );
  fireEvent.change(input, { target: { value: "5" } });
  fireEvent.click(screen.getByRole("button", { name: /saveBar.action/ }));
  fireEvent.click(
    await screen.findByRole("button", { name: "systemConfig.save.confirm" })
  );
  fireEvent.change(input, { target: { value: "7" } });
  await act(async () =>
    pending.resolve({
      saved: true,
      notification: "published",
      items: [item("MAX_TENANT_COUNT", 5)],
    })
  );

  await waitFor(() => expect(input).toHaveValue("7"));
  expect(screen.getByText("systemConfig.saveBar.count")).toBeInTheDocument();
});

test("keeps drafts after save failure and background refresh", async () => {
  state.save.mockRejectedValue(new Error("database unavailable"));
  state.list.mockResolvedValue({
    items: [item("MAX_TENANT_COUNT")],
    total: 1,
  });
  renderPage();

  const input = await screen.findByLabelText(
    "systemConfig.param.MAX_TENANT_COUNT.label"
  );
  fireEvent.change(input, { target: { value: "5" } });
  fireEvent.click(screen.getByRole("button", { name: /saveBar.action/ }));
  fireEvent.click(
    await screen.findByRole("button", { name: "systemConfig.save.confirm" })
  );
  await waitFor(() => expect(state.save).toHaveBeenCalled());
  expect(input).toHaveValue("5");

  state.list.mockResolvedValue({
    items: [item("MAX_TENANT_COUNT", 50)],
    total: 1,
  });
  fireEvent.click(screen.getByRole("button", { name: "systemConfig.refresh" }));
  await waitFor(() => expect(state.list).toHaveBeenCalledTimes(2));
  expect(input).toHaveValue("5");
});

test("shows a retryable query error without demo content", async () => {
  state.list.mockRejectedValue(new Error("ops unavailable"));
  renderPage();

  expect(await screen.findByText("ops unavailable")).toBeInTheDocument();
  expect(
    screen.getByRole("button", { name: "systemConfig.retry" })
  ).toBeInTheDocument();
  expect(screen.queryByText("systemConfig.demoBadge")).not.toBeInTheDocument();
  expect(screen.queryByTestId("config-summary")).not.toBeInTheDocument();
});

test("confirms before history navigation with unsaved changes", async () => {
  const confirmation = vi.spyOn(window, "confirm").mockReturnValue(false);
  renderPage();

  const input = await screen.findByLabelText(
    "systemConfig.param.MAX_TENANT_COUNT.label"
  );
  window.dispatchEvent(new PopStateEvent("popstate"));
  expect(confirmation).not.toHaveBeenCalled();

  fireEvent.change(input, { target: { value: "5" } });
  window.dispatchEvent(new PopStateEvent("popstate"));

  await waitFor(() =>
    expect(confirmation).toHaveBeenCalledWith("systemConfig.leaveWarning")
  );
  confirmation.mockRestore();
});

test("keeps cached configuration editable after a background refresh failure", async () => {
  renderPage();
  const input = await screen.findByLabelText(
    "systemConfig.param.MAX_TENANT_COUNT.label"
  );
  state.list.mockRejectedValueOnce(new Error("refresh failed"));

  fireEvent.click(screen.getByRole("button", { name: "systemConfig.refresh" }));

  expect(await screen.findByText("refresh failed")).toBeInTheDocument();
  expect(screen.getByTestId("config-row-MAX_TENANT_COUNT")).toBeInTheDocument();
  fireEvent.change(input, { target: { value: "5" } });
  expect(input).toHaveValue("5");
});
