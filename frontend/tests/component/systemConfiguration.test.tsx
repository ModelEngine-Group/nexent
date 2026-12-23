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
import { validateConfigValue } from "@/features/system-config/systemConfigData";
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
      if (
        key.startsWith("systemConfig.sandbox.") ||
        [
          "common.cancel",
          "common.close",
          "common.save",
          "common.edit",
        ].includes(key)
      ) {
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
  "MAX_GROUP_MEMBERS",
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
  "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS",
  "AGENT_AUTOMATION_MAX_CONCURRENT_RUNS",
  "AGENT_AUTOMATION_LEASE_SECONDS",
  "AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS",
  "DREAMING_SCHEDULER_POLL_SECONDS",
  "DREAMING_SCHEDULER_LEASE_SECONDS",
  "DREAMING_SCHEDULER_MAX_CONCURRENCY",
  "AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS",
  "AGENT_AUTOMATION_MIN_INTERVAL_SECONDS",
  "NORTHBOUND_IDEMPOTENCY_TTL_SECONDS",
  "MMR_LAMBDA",
  "MMR_CANDIDATE_TOP_K",
  "MMR_FINAL_TOP_K",
  "MMR_DUPLICATE_THRESHOLD",
  "MEMORY_TOKEN_BUDGET",
  "RECENCY_HALF_LIFE_DAYS",
  "HIDE_HOME_PAGE",
  "TAG_DOCUMENT_PROJECTION_ENABLED",
  "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS",
];

const RANGES: Record<string, [number, number]> = {
  AGENT_AUTOMATION_POLL_INTERVAL_SECONDS: [1, 60],
  AGENT_AUTOMATION_MAX_CONCURRENT_RUNS: [1, 16],
  AGENT_AUTOMATION_LEASE_SECONDS: [30, 3600],
  AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS: [5, 300],
  DREAMING_SCHEDULER_POLL_SECONDS: [1, 60],
  DREAMING_SCHEDULER_LEASE_SECONDS: [30, 3600],
  DREAMING_SCHEDULER_MAX_CONCURRENCY: [1, 8],
  AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS: [60, 7200],
  AGENT_AUTOMATION_MIN_INTERVAL_SECONDS: [1, 3600],
  NORTHBOUND_IDEMPOTENCY_TTL_SECONDS: [60, 86400],
  MMR_LAMBDA: [0, 1],
  MMR_CANDIDATE_TOP_K: [1, 200],
  MMR_FINAL_TOP_K: [1, 200],
  MMR_DUPLICATE_THRESHOLD: [0, 1],
  MEMORY_TOKEN_BUDGET: [100, 16000],
  RECENCY_HALF_LIFE_DAYS: [1, 365],
  A2A_AGENT_INVOCATION_TIMEOUT_SECONDS: [10, 3600],
};

const NUMBER_KEYS = new Set([
  "MAX_KNOWLEDGE_FILE_SIZE_MB",
  "MCP_REQUEST_TIMEOUT_SECONDS",
  "MAX_EVALUATION_SET_FILE_SIZE_MB",
  "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS",
  "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS",
  "MAX_SKILL_UPLOAD_SIZE_MB",
  "DREAMING_SCHEDULER_POLL_SECONDS",
  "DREAMING_SCHEDULER_LEASE_SECONDS",
  "MMR_LAMBDA",
  "MMR_DUPLICATE_THRESHOLD",
  "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS",
]);

const BOOLEAN_KEYS = new Set([
  "LLM_INCLUDE_LOGPROBS",
  "HIDE_HOME_PAGE",
  "TAG_DOCUMENT_PROJECTION_ENABLED",
]);

const SCHEDULER_KEYS = new Set([
  "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS",
  "AGENT_AUTOMATION_MAX_CONCURRENT_RUNS",
  "AGENT_AUTOMATION_LEASE_SECONDS",
  "AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS",
  "DREAMING_SCHEDULER_POLL_SECONDS",
  "DREAMING_SCHEDULER_LEASE_SECONDS",
  "DREAMING_SCHEDULER_MAX_CONCURRENCY",
  "AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS",
  "AGENT_AUTOMATION_MIN_INTERVAL_SECONDS",
]);

const MEMORY_KEYS = new Set([
  "MMR_LAMBDA",
  "MMR_CANDIDATE_TOP_K",
  "MMR_FINAL_TOP_K",
  "MMR_DUPLICATE_THRESHOLD",
  "MEMORY_TOKEN_BUDGET",
  "RECENCY_HALF_LIFE_DAYS",
]);

function groupFor(key: string): SystemConfigurationItem["group"] {
  if (SCHEDULER_KEYS.has(key)) return "scheduler";
  if (MEMORY_KEYS.has(key)) return "memory";
  if (key === "NORTHBOUND_IDEMPOTENCY_TTL_SECONDS") return "northbound";
  if (key === "HIDE_HOME_PAGE" || key === "TAG_DOCUMENT_PROJECTION_ENABLED")
    return "visibility";
  if (key === "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS") return "integration";
  if (
    key === "LLM_INCLUDE_LOGPROBS" ||
    key === "MCP_REQUEST_TIMEOUT_SECONDS" ||
    key === "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS" ||
    key === "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS"
  )
    return "runtime";
  if (key.includes("SIZE")) return "upload";
  if (
    key === "MAX_TENANT_COUNT" ||
    key === "MAX_USERS_PER_TENANT" ||
    key === "MAX_GROUPS_PER_TENANT" ||
    key === "MAX_GROUP_MEMBERS" ||
    key === "MAX_ADMINS_PER_TENANT"
  )
    return "tenant";
  return "capacity";
}

function item(
  key: string,
  value: number | boolean = 100
): SystemConfigurationItem {
  const kind = BOOLEAN_KEYS.has(key)
    ? "boolean"
    : NUMBER_KEYS.has(key)
      ? "number"
      : "integer";
  const range = RANGES[key];
  return {
    key,
    value: kind === "boolean" ? Boolean(value) : value,
    default_value: kind === "boolean" ? Boolean(value) : value,
    kind,
    group: groupFor(key),
    label_key: `systemConfig.param.${key}.label`,
    description_key: `systemConfig.param.${key}.desc`,
    unit_key: key.includes("TIMEOUT")
      ? "systemConfig.unit.second"
      : key.includes("SECONDS")
        ? "systemConfig.unit.second"
        : key.includes("MAX_CONCURRENT") || key.includes("MAX_CONCURRENCY")
          ? "systemConfig.unit.task"
          : key.includes("TOP_K")
            ? "systemConfig.unit.item"
            : key.includes("TOKEN_BUDGET")
              ? "systemConfig.unit.token"
              : key.includes("DAYS")
                ? "systemConfig.unit.day"
                : null,
    effect_key: "systemConfig.effect.nextRun",
    recommendation_available: false,
    minimum: range?.[0] ?? null,
    maximum: range?.[1] ?? null,
  };
}

function response(): SystemConfigurationListResponse {
  return { items: KEYS.map((key) => item(key)), total: 38 };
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
    fireEvent.click(screen.getByText("systemConfig.tabs.parameters"));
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
  total: 2,
  page: 1,
  page_size: 10,
  network_mode: "restricted",
  desired_version: 3,
  applied_version: 3,
  status: "applied",
};

beforeEach(() => {
  window.localStorage.clear();
  state.readRules.mockReset().mockResolvedValue(policy);
  state.saveRules.mockReset().mockResolvedValue({
    desired_version: 4,
    total: 2,
    notification: "published",
  });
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
  expect(screen.getByText("沙箱网络地址白名单")).toBeInTheDocument();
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
  expect(screen.getAllByTestId(/^config-row-/)).toHaveLength(10);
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

function selectCategory(name: string) {
  fireEvent.mouseDown(
    screen.getByRole("combobox", { name: "systemConfig.filter.category" })
  );
  fireEvent.click(screen.getByRole("option", { name }));
}

function renderSandbox() {
  state.list.mockResolvedValue({ items: [item("MAX_TENANT_COUNT")], total: 1 });
  renderPage();
  selectCategory("沙箱管理");
}

test("keeps the independent sandbox editor available when filtering unsaved parameters", async () => {
  renderPage();
  await screen.findByTestId("config-row-MAX_TENANT_COUNT");
  const toggle = screen.getByRole("switch", {
    name: "systemConfig.onlyModified",
  });
  fireEvent.click(toggle);
  await waitFor(() =>
    expect(screen.queryAllByTestId(/^config-row-/)).toHaveLength(0)
  );
  selectCategory("沙箱管理");
  expect(
    screen.queryByRole("switch", { name: "systemConfig.onlyModified" })
  ).toBeNull();
  expect(state.readRules).not.toHaveBeenCalled();
  expect(screen.queryByText(/已保存版本|已生效版本/)).toBeNull();
  selectCategory("systemConfig.filter.all 38");
  expect(
    screen.getByRole("switch", { name: "systemConfig.onlyModified" })
  ).toBeChecked();
});

test("loads the first page only after opening and edits one text row", async () => {
  renderSandbox();
  expect(state.readRules).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByText(/^设\s*置$/));
  const dialog = within(await screen.findByRole("dialog"));
  await dialog.findByText("api.example.com");
  expect(state.readRules).toHaveBeenCalledWith(1, 10, expect.any(AbortSignal));
  expect(dialog.queryByLabelText("地址")).toBeNull();
  expect(dialog.getAllByText("删除")).toHaveLength(2);
  fireEvent.click(dialog.getAllByText("编辑")[0]);
  expect(dialog.getByLabelText("地址")).toHaveValue("api.example.com");
  expect(dialog.getByText("10.20.30.40")).toBeInTheDocument();
});

async function openSandboxEditor() {
  renderSandbox();
  fireEvent.click(await screen.findByText(/^设\s*置$/));
  const editor = within(await screen.findByRole("dialog"));
  await editor.findByText("api.example.com");
  return editor;
}
type Editor = Awaited<ReturnType<typeof openSandboxEditor>>;
function selectType(editor: Editor, label: string) {
  const type = editor.getByLabelText("地址类型");
  fireEvent.mouseDown(type);
  fireEvent.click(
    screen.getByText(label, { selector: ".ant-select-item-option-content" })
  );
}
function input(editor: Editor, label: string, value: string) {
  fireEvent.change(editor.getByLabelText(label), { target: { value } });
}
test.each([
  ["restricted", "pending", null, "待生效"],
  ["restricted", "failed", null, "生效失败"],
  ["disabled", "inactive", null, "当前模式不使用白名单"],
  ["enabled", "inactive", null, "当前模式不使用白名单"],
  ["restricted", "applied", 2, "待生效"],
])(
  "shows unconfirmed status inside the modal for %s / %s",
  async (mode, status, version, label) => {
    state.readRules.mockResolvedValue({
      ...policy,
      network_mode: mode,
      status,
      applied_version: version,
    });
    const editor = await openSandboxEditor();
    expect(editor.getByText(String(label))).toBeInTheDocument();
    expect(screen.queryByText(/已生效 \d+ 条/)).toBeNull();
  }
);

test("validates the selected row immediately, preserves invalid ports, and cancels without writes", async () => {
  const editor = await openSandboxEditor();
  fireEvent.click(editor.getAllByText("编辑")[0]);
  selectType(editor, "IP");
  expect(editor.getByText("请输入正确的IP！")).toBeInTheDocument();
  input(editor, "地址", "192.0.2.999");
  expect(editor.getByLabelText("地址")).toHaveAttribute("aria-invalid", "true");
  for (const address of ["192.0.2.1", "2001:db8::1"]) {
    input(editor, "地址", address);
    expect(editor.queryByText("请输入正确的IP！")).toBeNull();
  }
  input(editor, "地址", "2001:::1");
  expect(editor.getByText("请输入正确的IP！")).toBeInTheDocument();
  selectType(editor, "域名");
  expect(editor.getByText("请输入正确的域名！")).toBeInTheDocument();
  input(editor, "地址", "example.com");
  for (const invalid of ["", "0", "65536", "1.5", "abc"]) {
    input(editor, "端口", invalid);
    fireEvent.blur(editor.getByLabelText("端口"));
    fireEvent.click(editor.getByText("保存"));
    expect(editor.getByText("请输入正确的端口！")).toBeInTheDocument();
    expect(editor.getByLabelText("端口")).toHaveValue(invalid);
  }
  fireEvent.click(editor.getByText("取消"));
  expect(editor.getByText("api.example.com")).toBeInTheDocument();
  fireEvent.click(editor.getAllByText("编辑")[1]);
  selectType(editor, "域名");
  expect(editor.getByText("请输入正确的域名！")).toBeInTheDocument();
  selectType(editor, "IP");
  expect(editor.queryByText("请输入正确的域名！")).toBeNull();
  expect(state.saveRules).not.toHaveBeenCalled();
});

test("steps only the selected port and saves the numeric value with its global index", async () => {
  const editor = await openSandboxEditor();
  fireEvent.click(editor.getAllByText("编辑")[0]);
  const first = editor.getByLabelText("端口");
  const step = (key: string) => fireEvent.keyDown(first, { key });
  step("ArrowUp");
  expect(first).toHaveValue("444");
  step("ArrowDown");
  expect(first).toHaveValue("443");
  input(editor, "端口", "1");
  step("ArrowDown");
  expect(first).toHaveValue("1");
  input(editor, "端口", "65535");
  step("ArrowUp");
  expect(first).toHaveValue("65535");
  step("ArrowDown");
  expect(first).toHaveValue("65534");
  expect(editor.getByText("8080")).toBeInTheDocument();
  input(editor, "备注", "new");
  state.readRules.mockResolvedValue({
    ...policy,
    desired_version: 4,
    rules: [
      { ...policy.rules[0], port: 65534, remark: "new" },
      policy.rules[1],
    ],
  });
  fireEvent.click(editor.getByText("保存"));
  await editor.findByText("65534");
  expect(state.saveRules).toHaveBeenCalledWith({
    expected_version: 3,
    action: "update",
    index: 0,
    rule: { ...policy.rules[0], port: 65534, remark: "new" },
  });
});

test("prevents local duplicates and keeps an added row on cross-page rejection", async () => {
  const editor = await openSandboxEditor();
  fireEvent.click(editor.getByText("添加地址"));
  fireEvent.click(editor.getByText("保存"));
  expect(editor.getByText("请输入正确的域名！")).toBeInTheDocument();
  input(editor, "地址", "API.example.com.");
  fireEvent.click(editor.getByText("保存"));
  expect(
    editor.getByText(zh["systemConfig.sandbox.duplicate"])
  ).toBeInTheDocument();
  expect(state.saveRules).not.toHaveBeenCalled();
  input(editor, "地址", "external.example.com");
  state.saveRules.mockRejectedValueOnce({ code: "ALLOWLIST_DUPLICATE" });
  fireEvent.click(editor.getByText("保存"));
  await editor.findByText(zh["systemConfig.sandbox.duplicate"]);
  expect(editor.getByLabelText("地址")).toHaveValue("external.example.com");
  input(editor, "地址", "new.example.com");
  state.saveRules.mockResolvedValue({
    desired_version: 4,
    total: 3,
    notification: "degraded",
  });
  state.readRules.mockResolvedValue({
    ...policy,
    desired_version: 4,
    total: 3,
    rules: [
      ...policy.rules,
      { type: "domain", address: "new.example.com", port: 443 },
    ],
  });
  fireEvent.click(editor.getByText("保存"));
  await editor.findByText("new.example.com");
  expect(state.saveRules).toHaveBeenLastCalledWith({
    action: "add",
    expected_version: 3,
    rule: { type: "domain", address: "new.example.com", port: 443 },
  });
  expect(
    editor.getByText(zh["systemConfig.sandbox.notificationFailed"])
  ).toBeInTheDocument();
});

test("explains save failures and confirms before discarding a draft", async () => {
  const editor = await openSandboxEditor();
  fireEvent.click(editor.getByText("添加地址"));
  fireEvent.click(editor.getByText("保存"));
  expect(editor.getByText("请输入正确的域名！")).toBeInTheDocument();
  expect(state.saveRules).not.toHaveBeenCalled();
  input(editor, "地址", "new.example.org");
  for (const [code, key] of [
    [422, "systemConfig.sandbox.invalid"],
    ["ALLOWLIST_LIMIT", "systemConfig.sandbox.limit"],
    [503, "systemConfig.sandbox.saveFailed"],
  ] as const) {
    state.saveRules.mockRejectedValueOnce({ code });
    fireEvent.click(editor.getByText("保存"));
    await editor.findByText(zh[key]);
    expect(editor.getByLabelText("地址")).toHaveValue("new.example.org");
    input(editor, "备注", String(code));
  }
  fireEvent.click(editor.getByText(/^关\s*闭$/));
  await screen.findByText("放弃当前行的修改？", {
    selector: ".ant-modal-confirm-title",
  });
  fireEvent.click(screen.getByText("放弃修改"));
  await waitFor(() => expect(screen.queryByLabelText("地址")).toBeNull());
});

test("loads the requested page only and confirms deletion on the last page", async () => {
  const first = {
    ...policy,
    total: 11,
    rules: Array.from({ length: 10 }, (_, i) => ({
      ...policy.rules[0],
      address: i === 0 ? "api.example.com" : "a" + i + ".example.com",
    })),
  };
  const last = { ...policy, total: 11, page: 2, rules: [policy.rules[1]] };
  state.readRules.mockImplementation(async (page: number) =>
    page === 1 ? first : last
  );
  const editor = await openSandboxEditor();
  expect(state.readRules).toHaveBeenCalledTimes(1);
  fireEvent.click(editor.getByText("2", { selector: "a" }));
  await editor.findByText("10.20.30.40");
  expect(state.readRules).toHaveBeenLastCalledWith(2, 10, expect.anything());
  state.saveRules.mockResolvedValue({ total: 10, desired_version: 4 });
  state.readRules.mockResolvedValue({
    ...first,
    total: 10,
    desired_version: 4,
  });
  fireEvent.click(editor.getByText("删除"));
  const confirm = await screen.findByText("确定删除这条地址？");
  expect(state.saveRules).not.toHaveBeenCalled();
  fireEvent.click(
    within(confirm.closest(".ant-popconfirm") as HTMLElement).getByText(
      /^删\s*除$/
    )
  );
  await editor.findByText("api.example.com");
  expect(state.saveRules).toHaveBeenCalledWith({
    action: "delete",
    index: 10,
    expected_version: 3,
  });
  expect(state.readRules).toHaveBeenLastCalledWith(1, 10, expect.anything());
});

test("clear requires confirmation and submits no partial list", async () => {
  const editor = await openSandboxEditor();
  fireEvent.click(editor.getByText("清空名单"));
  const prompt = await screen.findByText("确定清空名单？");
  expect(state.saveRules).not.toHaveBeenCalled();
  state.readRules.mockResolvedValue({
    ...policy,
    total: 0,
    rules: [],
    desired_version: 4,
  });
  state.saveRules.mockResolvedValue({ total: 0, desired_version: 4 });
  fireEvent.click(
    within(prompt.closest(".ant-popconfirm") as HTMLElement).getByText(
      "清空名单"
    )
  );
  await editor.findByText(zh["systemConfig.sandbox.empty"]);
  expect(state.saveRules).toHaveBeenCalledWith({
    action: "clear",
    expected_version: 3,
  });
  expect(editor.getByText("清空名单").closest("button")).toBeDisabled();
});

test("allows editing after catalog failure and preserves the draft after a conflict", async () => {
  state.list.mockRejectedValue(new Error("catalog unavailable"));
  renderPage();
  await screen.findByText("catalog unavailable");
  fireEvent.click(screen.getByText(/^设\s*置$/));
  const editor = within(await screen.findByRole("dialog"));
  await editor.findByText("api.example.com");
  fireEvent.click(editor.getAllByText("编辑")[0]);
  input(editor, "地址", "draft.example.org");
  state.saveRules.mockRejectedValue({ code: "ALLOWLIST_VERSION_CONFLICT" });
  fireEvent.click(editor.getByText("保存"));
  await editor.findByText(zh["systemConfig.sandbox.changed"]);
  expect(editor.getByLabelText("地址")).toHaveValue("draft.example.org");
  expect(editor.getByText("保存").closest("button")).toBeDisabled();
  fireEvent.click(editor.getByText("取消"));
  await waitFor(() => expect(state.readRules).toHaveBeenCalledTimes(2));
});

test("rechecks policy receipts and does not overwrite an open row after a newer version", async () => {
  const editor = await openSandboxEditor();
  state.readRules.mockResolvedValue({
    ...policy,
    status: "pending",
    applied_version: null,
  });
  await editor.findByText("待生效", {}, { timeout: 8000 });
  fireEvent.click(editor.getAllByText("编辑")[1]);
  input(editor, "地址", "192.0.2.1");
  state.readRules.mockResolvedValue({
    ...policy,
    desired_version: 4,
    applied_version: 4,
    total: 0,
    rules: [],
  });
  fireEvent.click(screen.getByLabelText("systemConfig.refresh"));
  await editor.findByText(zh["systemConfig.sandbox.changed"]);
  expect(editor.getByLabelText("地址")).toHaveValue("192.0.2.1");
});

test("cancels a stale read before saving and never reopens older rules", async () => {
  const pending = deferred();
  const editor = await openSandboxEditor();
  state.readRules.mockReturnValueOnce(pending.promise);
  fireEvent.click(screen.getByLabelText("systemConfig.refresh"));
  await waitFor(() => expect(state.readRules).toHaveBeenCalledTimes(2));
  const signal = state.readRules.mock.calls[1][2] as AbortSignal;
  const updated = { ...policy.rules[0], address: "new.example.org" };
  state.readRules.mockResolvedValue({
    ...policy,
    rules: [updated],
    total: 1,
    desired_version: 4,
    applied_version: null,
    status: "pending",
  });
  fireEvent.click(editor.getAllByText("编辑")[0]);
  input(editor, "地址", updated.address);
  fireEvent.click(editor.getByText("保存"));
  await editor.findByText(updated.address);
  expect(signal.aborted).toBe(true);
  await act(async () => pending.resolve(policy));
  fireEvent.click(editor.getByText(/^关\s*闭$/));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  fireEvent.click(screen.getByText(/^设\s*置$/));
  expect(await screen.findByText(updated.address)).toBeInTheDocument();
});

test("keeps parameters available and retries an incomplete allowlist response", async () => {
  state.readRules.mockResolvedValueOnce({ data: {} });
  renderPage();
  await screen.findByTestId("config-table");
  fireEvent.click(screen.getByText(/^设\s*置$/));
  await screen.findByText("无法加载沙箱网络地址白名单。");
  expect(screen.getByTestId("config-table")).toBeInTheDocument();
  expect(screen.getByText("添加地址").closest("button")).toBeDisabled();
  fireEvent.click(screen.getByText("重新加载"));
  await screen.findByText("api.example.com");
});

test("persists the selected page size across remounts and filter changes", async () => {
  const first = renderPage();
  await screen.findByTestId("config-row-MAX_TENANT_COUNT");
  expect(screen.getAllByTestId(/^config-row-/)).toHaveLength(10);

  fireEvent.mouseDown(
    within(
      document.querySelector(".ant-pagination-options") as HTMLElement
    ).getByRole("combobox")
  );
  await waitFor(() =>
    expect(
      screen.getAllByRole("option").map((option) => option.textContent)
    ).toEqual(["10 / page", "20 / page", "50 / page", "100 / page"])
  );
  fireEvent.click(screen.getByText("20 / page"));
  await waitFor(() =>
    expect(screen.getAllByTestId(/^config-row-/)).toHaveLength(20)
  );
  expect(
    window.localStorage.getItem(
      "nexent-table-page-size:system-config.parameters"
    )
  ).toBe("20");

  first.unmount();
  renderPage();
  await screen.findByTestId("config-row-MAX_TENANT_COUNT");
  await waitFor(() =>
    expect(screen.getAllByTestId(/^config-row-/)).toHaveLength(20)
  );

  fireEvent.change(
    screen.getByPlaceholderText("systemConfig.searchPlaceholder"),
    { target: { value: "MAX_TENANT_COUNT" } }
  );
  await waitFor(() =>
    expect(screen.getAllByTestId(/^config-row-/)).toHaveLength(1)
  );
  fireEvent.change(
    screen.getByPlaceholderText("systemConfig.searchPlaceholder"),
    { target: { value: "" } }
  );
  await waitFor(() =>
    expect(screen.getAllByTestId(/^config-row-/)).toHaveLength(20)
  );
});

test("filters parameters with a single-select category dropdown", async () => {
  renderPage();
  await screen.findByTestId("config-row-MAX_TENANT_COUNT");

  const category = screen.getByRole("combobox", {
    name: "systemConfig.filter.category",
  });
  fireEvent.mouseDown(category);
  await waitFor(() =>
    expect(
      screen.getAllByRole("option").map((option) => option.textContent)
    ).toEqual([
      "systemConfig.filter.all 38",
      "systemConfig.group.tenant 5",
      "systemConfig.group.capacity 7",
      "systemConfig.group.upload 3",
      "systemConfig.group.runtime 4",
      "systemConfig.group.scheduler 9",
      "systemConfig.group.northbound 1",
      "systemConfig.group.memory 6",
      "systemConfig.group.visibility 2",
      "systemConfig.group.integration 1",
      "沙箱管理",
    ])
  );

  fireEvent.click(screen.getByText("systemConfig.group.upload 3"));
  await waitFor(() =>
    expect(screen.getAllByTestId(/^config-row-/)).toHaveLength(3)
  );
  expect(
    screen.getByTestId("config-row-MAX_KNOWLEDGE_FILE_SIZE_MB")
  ).toBeInTheDocument();
  expect(
    screen.queryByTestId("config-row-MAX_TENANT_COUNT")
  ).not.toBeInTheDocument();

  fireEvent.mouseDown(category);
  fireEvent.click(await screen.findByText("systemConfig.filter.all 38"));
  await waitFor(() =>
    expect(screen.getAllByTestId(/^config-row-/)).toHaveLength(10)
  );
  expect(screen.getByTestId("config-row-MAX_TENANT_COUNT")).toBeInTheDocument();
});

test("renders reviewed ranges and validates both boundaries", async () => {
  const lambda = item("MMR_LAMBDA", 0.7);
  expect(validateConfigValue(lambda, 0)).toBeNull();
  expect(validateConfigValue(lambda, 1)).toBeNull();
  expect(validateConfigValue(lambda, 1.01)).toBe("systemConfig.error.range");
  expect(validateConfigValue(lambda, -0.01)).toBe("systemConfig.error.range");

  state.list.mockResolvedValue({ items: [lambda], total: 1 });
  renderPage();

  expect(await screen.findByText("0 – 1")).toBeInTheDocument();
  const input = screen.getByRole("spinbutton", {
    name: "systemConfig.param.MMR_LAMBDA.label",
  });
  expect(input).toHaveAttribute("aria-valuemin", "0");
  expect(input).toHaveAttribute("aria-valuemax", "1");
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
  const detailButton = within(row).getByRole("button", {
    name: /systemConfig.detail.openFor/,
  });
  expect(detailButton).toHaveClass("ant-btn-link");
  fireEvent.click(detailButton);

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

  const backdrop = document.querySelector(".ant-modal-wrap")!;
  fireEvent.mouseDown(backdrop);
  fireEvent.click(backdrop);
  await waitFor(() =>
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
  );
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
