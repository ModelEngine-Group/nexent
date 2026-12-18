// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";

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
  "DOCUMENT_DELETE_DRAIN_TIMEOUT_S",
  "DOCUMENT_DELETE_RETRY_INTERVAL_S",
  "NORTHBOUND_IDEMPOTENCY_TTL_SECONDS",
  "MMR_LAMBDA",
  "MMR_CANDIDATE_TOP_K",
  "MMR_FINAL_TOP_K",
  "MMR_DUPLICATE_THRESHOLD",
  "MEMORY_TOKEN_BUDGET",
  "RECENCY_HALF_LIFE_DAYS",
  "DREAMING_MAX_AGE_DAYS",
  "DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS",
  "HIDE_HOME_PAGE",
  "TAG_DOCUMENT_PROJECTION_ENABLED",
  "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS",
];

const DEFAULT_VALUES: Record<string, number | boolean> = {
  LLM_INCLUDE_LOGPROBS: false,
  AGENT_AUTOMATION_POLL_INTERVAL_SECONDS: 5,
  AGENT_AUTOMATION_MAX_CONCURRENT_RUNS: 2,
  AGENT_AUTOMATION_LEASE_SECONDS: 120,
  AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS: 30,
  DREAMING_SCHEDULER_POLL_SECONDS: 5,
  DREAMING_SCHEDULER_LEASE_SECONDS: 120,
  DREAMING_SCHEDULER_MAX_CONCURRENCY: 1,
  AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS: 1800,
  AGENT_AUTOMATION_MIN_INTERVAL_SECONDS: 5,
  DOCUMENT_DELETE_DRAIN_TIMEOUT_S: 30,
  DOCUMENT_DELETE_RETRY_INTERVAL_S: 2,
  NORTHBOUND_IDEMPOTENCY_TTL_SECONDS: 600,
  MMR_LAMBDA: 0.7,
  MMR_CANDIDATE_TOP_K: 10,
  MMR_FINAL_TOP_K: 5,
  MMR_DUPLICATE_THRESHOLD: 0.92,
  MEMORY_TOKEN_BUDGET: 2000,
  RECENCY_HALF_LIFE_DAYS: 14,
  DREAMING_MAX_AGE_DAYS: 30,
  DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS: 1,
  HIDE_HOME_PAGE: true,
  TAG_DOCUMENT_PROJECTION_ENABLED: true,
  A2A_AGENT_INVOCATION_TIMEOUT_SECONDS: 900,
};

const BOOLEAN_KEYS = new Set([
  "LLM_INCLUDE_LOGPROBS",
  "HIDE_HOME_PAGE",
  "TAG_DOCUMENT_PROJECTION_ENABLED",
]);
const NUMBER_KEYS = new Set([
  "MCP_REQUEST_TIMEOUT_SECONDS",
  "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS",
  "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS",
  "DREAMING_SCHEDULER_POLL_SECONDS",
  "DREAMING_SCHEDULER_LEASE_SECONDS",
  "DOCUMENT_DELETE_DRAIN_TIMEOUT_S",
  "DOCUMENT_DELETE_RETRY_INTERVAL_S",
  "MMR_LAMBDA",
  "MMR_DUPLICATE_THRESHOLD",
  "DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS",
  "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS",
]);
const RANGES: Record<string, [number | null, number | null]> = {
  AGENT_AUTOMATION_POLL_INTERVAL_SECONDS: [1, 60],
  AGENT_AUTOMATION_MAX_CONCURRENT_RUNS: [1, 16],
  AGENT_AUTOMATION_LEASE_SECONDS: [30, 3600],
  AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS: [5, 300],
  DREAMING_SCHEDULER_POLL_SECONDS: [1, 60],
  DREAMING_SCHEDULER_LEASE_SECONDS: [30, 3600],
  DREAMING_SCHEDULER_MAX_CONCURRENCY: [1, 8],
  AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS: [60, 7200],
  AGENT_AUTOMATION_MIN_INTERVAL_SECONDS: [1, 3600],
  DOCUMENT_DELETE_DRAIN_TIMEOUT_S: [1, 300],
  DOCUMENT_DELETE_RETRY_INTERVAL_S: [0.2, 60],
  NORTHBOUND_IDEMPOTENCY_TTL_SECONDS: [60, 86400],
  MMR_LAMBDA: [0, 1],
  MMR_CANDIDATE_TOP_K: [1, 200],
  MMR_FINAL_TOP_K: [1, 200],
  MMR_DUPLICATE_THRESHOLD: [0, 1],
  MEMORY_TOKEN_BUDGET: [100, 16000],
  RECENCY_HALF_LIFE_DAYS: [1, 365],
  DREAMING_MAX_AGE_DAYS: [1, 365],
  DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS: [0.1, 30],
  A2A_AGENT_INVOCATION_TIMEOUT_SECONDS: [10, 3600],
};

function groupFor(key: string) {
  if (
    key === "LLM_INCLUDE_LOGPROBS" ||
    key.startsWith("MCP_") ||
    key.startsWith("RUNTIME_")
  )
    return "runtime";
  if (
    key.startsWith("AGENT_AUTOMATION_") ||
    key.startsWith("DREAMING_SCHEDULER_")
  )
    return "scheduler";
  if (key.startsWith("DOCUMENT_DELETE_")) return "document";
  if (key.startsWith("NORTHBOUND_")) return "northbound";
  if (
    key.startsWith("MMR_") ||
    key.startsWith("MEMORY_") ||
    key.startsWith("RECENCY_") ||
    key.startsWith("DREAMING_")
  )
    return "memory";
  if (key === "HIDE_HOME_PAGE" || key === "TAG_DOCUMENT_PROJECTION_ENABLED")
    return "visibility";
  if (key.startsWith("A2A_")) return "integration";
  if (key.includes("SIZE")) return "upload";
  if (
    key.includes("KNOWLEDGE") ||
    key === "MAX_MCP_SERVICES_PER_TENANT" ||
    key === "MAX_SKILLS_PER_TENANT" ||
    key.includes("CONVERSATION")
  )
    return "capacity";
  return "tenant";
}

function item(
  key: string,
  value: number | boolean = DEFAULT_VALUES[key] ?? 100,
) {
  const kind = BOOLEAN_KEYS.has(key)
    ? "boolean"
    : NUMBER_KEYS.has(key)
      ? "number"
      : "integer";
  const group = groupFor(key);
  const defaultValue = DEFAULT_VALUES[key] ?? 100;
  const [minimum, maximum] = RANGES[key] ?? [null, null];
  const unitKey = key.includes("TIMEOUT")
    ? "systemConfig.unit.second"
    : key.includes("SIZE")
      ? "systemConfig.unit.mb"
      : null;
  return {
    key,
    value,
    default_value: defaultValue,
    kind,
    group,
    label_key: `systemConfig.param.${key}.label`,
    description_key: `systemConfig.param.${key}.desc`,
    unit_key: unitKey,
    effect_key: "systemConfig.effect.nextRun",
    recommendation_available: false,
    minimum,
    maximum,
  };
}

journey("SYS-CONFIG-JOURNEY-D4-001", async ({ page, contract }) => {
  const writes: Record<string, number | boolean>[] = [];
  const savedValues: Record<string, number | boolean> = Object.fromEntries(
    KEYS.map((key) => [key, DEFAULT_VALUES[key] ?? 100]),
  );
  savedValues.MAX_TENANT_COUNT = 50;
  const leaveWarnings: string[] = [];
  let releaseSave: (() => void) | undefined;
  let releaseQuery: (() => void) | undefined;
  let holdSave = false;
  let delayQuery = false;
  let failSave = false;
  let authorized = true;
  let actorRole = "SU";
  let deniedActorChecked = false;
  let notification: "published" | "degraded" = "published";
  await page.context().addCookies([
    {
      name: "nexent_token_expires_at",
      value: String(Math.floor(Date.now() / 1000) + 3600),
      url: process.env.NEXENT_BASE_URL ?? "http://localhost:3000",
    },
  ]);
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    if (pathname === "/api/user/current_user_info") {
      return route.fulfill({
        json: {
          data: {
            user: {
              user_id: authorized ? "ops-user" : "denied-user",
              tenant_id: "ops-tenant",
              user_email: authorized
                ? "ops@example.invalid"
                : "denied@example.invalid",
              user_role: authorized ? actorRole : "USER",
              roles: authorized ? [actorRole] : ["USER"],
              auth_provider: "local",
              group_ids: [],
              permissions: authorized
                ? ["ops.configuration:read", "ops.configuration:update"]
                : [],
              accessiblePages: authorized
                ? ["/ops/configuration"]
                : ["/newchat"],
            },
          },
        },
      });
    }
    if (pathname === "/api/system_configurations") {
      if (!authorized || actorRole !== "SU") {
        return route.fulfill({
          status: 403,
          json: { detail: { code: "FORBIDDEN", message: "Access denied" } },
        });
      }
      if (request.method() === "GET") {
        if (delayQuery) {
          delayQuery = false;
          await new Promise<void>((resolve) => {
            releaseQuery = resolve;
          });
        }
        return route.fulfill({
          json: {
            items: KEYS.map((key) => item(key, savedValues[key])),
            total: 42,
          },
        });
      }
      const changes = request.postDataJSON().changes as Record<
        string,
        number | boolean
      >;
      writes.push(changes);
      if (failSave) {
        failSave = false;
        return route.abort("failed");
      }
      if (holdSave) {
        holdSave = false;
        await new Promise<void>((resolve) => {
          releaseSave = resolve;
        });
      }
      Object.assign(savedValues, changes);
      return route.fulfill({
        json: {
          saved: true,
          notification,
          items: Object.keys(changes).map((key) => item(key, savedValues[key])),
        },
      });
    }
    if (pathname === "/api/tenant_config/deployment_version") {
      return route.fulfill({
        json: {
          deployment_version: "full",
          app_version: "test",
          status: "success",
        },
      });
    }
    if (pathname === "/api/platform/quota/overview") {
      return route.fulfill({
        json: {
          platform_capacity_bytes: 107374182400,
          platform_capacity_readable: "100 GB",
          total_allocated_bytes: 0,
          total_allocated_readable: "0 B",
          total_actual_bytes: 0,
          total_actual_readable: "0 B",
          total_es_physical_bytes: 0,
          total_es_physical_readable: "0 B",
          remaining_allocatable_bytes: 107374182400,
          remaining_allocatable_readable: "100 GB",
          allocation_percentage: 0,
          tenants: [],
        },
      });
    }
    if (pathname === "/api/groups/list") {
      return route.fulfill({ json: { data: [], total: 0, message: "ok" } });
    }
    if (pathname === "/api/notifications") {
      return route.fulfill({
        json: {
          message: "OK",
          data: { items: [], pagination: { total: 0 } },
        },
      });
    }
    if (pathname.endsWith("/quota/usage")) {
      return route.fulfill({ json: { warning_enabled: false } });
    }
    return route.fulfill({ json: { data: {} } });
  });

  await contract.precondition(
    contract.expectedIds("preconditions")[0],
    async () => {
      await page.goto("/zh/ops/configuration");
      await expect(
        page.getByRole("heading", { name: "系统配置", exact: true }),
      ).toBeVisible();
      await expect(page.getByText("应用名称", { exact: true })).toBeVisible();
      await page.getByRole("tab", { name: "系统参数", exact: true }).click();
      await expect(page.locator("[data-testid^='config-row-']")).toHaveCount(
        10,
      );
    },
  );

  await contract.step(contract.expectedIds("steps")[0], async () => {
    await page.goto("/zh/users");
    await expect(page).toHaveURL(/\/zh\/users$/);
    await expect(
      page.getByRole("heading", { name: "个人信息", exact: true }),
    ).toBeVisible();
    await expect(page.getByText("无权限访问", { exact: true })).toHaveCount(0);

    await page.goto("/zh/ops/configuration");
    await expect(
      page.getByRole("heading", { name: "系统配置", exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("tab", { name: "系统配置", exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("tab", { name: "平台配额总览", exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("tab", { name: "系统参数", exact: true }),
    ).toBeVisible();
    await page.getByRole("tab", { name: "平台配额总览", exact: true }).click();
    await expect(
      page.getByText("平台配额总览", { exact: true }).last(),
    ).toBeVisible();
    await page.getByRole("tab", { name: "系统配置", exact: true }).click();
    await expect(page.getByText("应用名称", { exact: true })).toBeVisible();
    await page.getByRole("tab", { name: "系统参数", exact: true }).click();
    await expect(
      page.getByText(
        "统一管理租户、资源、调度、记忆、文档删除与运行时参数，由 management 与 runtime 按同一快照热更新。",
        { exact: true },
      ),
    ).toBeVisible();
    await expect(page.getByText("运维中心", { exact: true })).toHaveCount(0);
    await expect(page.getByText("推荐", { exact: true })).toHaveCount(0);
    await expect(page.getByText("应用详情", { exact: true })).toHaveCount(0);
    await expect(page.getByText("当前版本", { exact: true })).toHaveCount(0);
    await expect(page.getByText("自动刷新", { exact: true })).toHaveCount(0);
    await expect(page.getByTestId("config-summary")).toHaveCount(0);
    await expect(page.getByTestId("config-table")).toBeVisible();
    const parameterResize = page.getByRole("separator", {
      name: "调整参数列宽",
      exact: true,
    });
    await expect(parameterResize).toHaveAttribute("aria-valuenow", "340");
    await parameterResize.focus();
    await parameterResize.press("ArrowRight");
    await expect(parameterResize).toHaveAttribute("aria-valuenow", "356");
    await parameterResize.press("ArrowLeft");
    await expect(parameterResize).toHaveAttribute("aria-valuenow", "340");
    const resizeBox = await parameterResize.boundingBox();
    if (!resizeBox) throw new Error("Column resize handle must be visible");
    await page.mouse.move(
      resizeBox.x + resizeBox.width / 2,
      resizeBox.y + resizeBox.height / 2,
    );
    await page.mouse.down();
    await page.mouse.move(
      resizeBox.x + resizeBox.width / 2 + 16,
      resizeBox.y + resizeBox.height / 2,
      { steps: 4 },
    );
    await page.mouse.up();
    await expect(parameterResize).toHaveAttribute("aria-valuenow", "356");
    await parameterResize.press("ArrowLeft");
    await expect(parameterResize).toHaveAttribute("aria-valuenow", "340");
    await expect(
      page.getByTestId("config-row-MAX_TENANT_COUNT"),
    ).not.toContainText("MAX_TENANT_COUNT");
    await expect(page.getByText("共 42 条", { exact: true })).toBeVisible();
    await page.locator(".ant-pagination-next").click();
    await expect(page.locator("[data-testid^='config-row-']")).toHaveCount(10);
    await expect(
      page.getByTestId("config-row-MAX_MCP_SERVICES_PER_TENANT"),
    ).toBeVisible();
    await page
      .getByPlaceholder("搜索参数名称或环境变量键")
      .fill("MAX_TENANT_COUNT");
    await expect(page.locator("[data-testid^='config-row-']")).toHaveCount(1);
    await page.getByPlaceholder("搜索参数名称或环境变量键").fill("");
    await expect(page.locator("[data-testid^='config-row-']")).toHaveCount(10);
    const categorySelect = page.getByRole("combobox", {
      name: "分类",
      exact: true,
    });
    await categorySelect.click();
    await page.getByRole("option", { name: "文件上传 3", exact: true }).click();
    await expect(page.locator("[data-testid^='config-row-']")).toHaveCount(3);
    await categorySelect.click();
    await page
      .getByRole("option", { name: "模型与MCP 4", exact: true })
      .click();
    await expect(page.locator("[data-testid^='config-row-']")).toHaveCount(4);
    await categorySelect.click();
    await page.getByRole("option", { name: "全部 42", exact: true }).click();
    await expect(page.locator("[data-testid^='config-row-']")).toHaveCount(10);

    await page.goto("/en/ops/configuration");
    await expect(
      page.getByRole("heading", { name: "System Configuration", exact: true }),
    ).toBeVisible();
    await page
      .getByRole("tab", { name: "System Parameters", exact: true })
      .click();
    await expect(page.locator("[data-testid^='config-row-']")).toHaveCount(10);
    await page
      .getByPlaceholder("Search by setting name or environment key")
      .fill("Tenant limit");
    await expect(page.locator("[data-testid^='config-row-']")).toHaveCount(1);
    await expect(page.getByText("Tenant limit", { exact: true })).toBeVisible();

    actorRole = "OPS";
    await page.goto("/zh/ops/configuration");
    await expect(page.getByText("无权限访问", { exact: true })).toBeVisible();
    await expect(page.locator("[data-testid^='config-row-']")).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "系统配置", exact: true }),
    ).toHaveCount(0);
    const deniedResponse = await page.evaluate(async () => {
      const response = await fetch("/api/system_configurations");
      return { status: response.status, body: await response.text() };
    });
    expect(deniedResponse.status).toBe(403);
    expect(deniedResponse.body).not.toContain("MAX_TENANT_COUNT");
    deniedActorChecked = true;

    actorRole = "SU";
    await page.goto("/zh/ops/configuration");
    await expect(
      page.getByRole("heading", { name: "系统配置", exact: true }),
    ).toBeVisible();
    await page.getByRole("tab", { name: "系统参数", exact: true }).click();
    await expect(page.locator("[data-testid^='config-row-']")).toHaveCount(10);
  });

  await contract.step(contract.expectedIds("steps")[1], async () => {
    const input = page.getByRole("spinbutton", {
      name: "租户数量上限",
      exact: true,
    });
    const rowBox = await page
      .getByTestId("config-row-MAX_TENANT_COUNT")
      .boundingBox();
    const inputBox = await input.boundingBox();
    expect(rowBox).not.toBeNull();
    expect(inputBox).not.toBeNull();
    if (!rowBox || !inputBox)
      throw new Error("Value alignment requires visible layout boxes");
    expect(
      Math.abs(
        inputBox.y + inputBox.height / 2 - (rowBox.y + rowBox.height / 2),
      ),
    ).toBeLessThanOrEqual(1);
    const otherInput = page.getByRole("spinbutton", {
      name: "单租户用户上限",
      exact: true,
    });
    await otherInput.fill("123");
    const filterBox = await page.getByTestId("config-filter").boundingBox();
    const saveBarBox = await page.getByTestId("config-save-bar").boundingBox();
    expect(filterBox).not.toBeNull();
    expect(saveBarBox).not.toBeNull();
    if (!filterBox || !saveBarBox)
      throw new Error("Save bar alignment requires visible layout boxes");
    expect({
      left: saveBarBox.x,
      right: saveBarBox.x + saveBarBox.width,
    }).toEqual({
      left: filterBox.x,
      right: filterBox.x + filterBox.width,
    });
    await page.getByRole("button", { name: "放弃", exact: true }).click();
    await expect(otherInput).toHaveValue("100");
    await expect(
      page.getByRole("button", { name: "保存修改", exact: true }),
    ).toHaveCount(0);

    const detailLink = page.getByRole("button", {
      name: "查看租户数量上限详情",
      exact: true,
    });
    await expect(detailLink).toHaveClass(/ant-btn-link/);
    await detailLink.click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(
      page.getByTestId("config-detail-MAX_TENANT_COUNT"),
    ).toContainText("MAX_TENANT_COUNT");
    await page
      .getByRole("button", {
        name: "将租户数量上限恢复为默认值",
        exact: true,
      })
      .click();
    await expect(input).toHaveValue("100");
    await page.locator(".ant-modal-wrap").click({ position: { x: 8, y: 8 } });
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await page.getByRole("button", { name: "保存修改", exact: true }).click();
    await page.getByRole("button", { name: "确认保存", exact: true }).click();
    await expect(
      page.getByText("已保存 1 项参数，消费者将自动刷新", { exact: true }),
    ).toBeVisible();
    expect(writes[0]).toEqual({ MAX_TENANT_COUNT: 100 });
    await expect(input).toHaveValue("100");

    notification = "degraded";
    holdSave = true;
    await input.fill("5");
    await page.getByRole("button", { name: "保存修改", exact: true }).click();
    await page.getByRole("button", { name: "确认保存", exact: true }).click();
    await input.fill("7");
    await expect.poll(() => Boolean(releaseSave)).toBe(true);
    releaseSave?.();
    await expect(input).toHaveValue("7");
    expect(writes[1]).toEqual({ MAX_TENANT_COUNT: 5 });
    await expect(
      page.getByText(
        "已保存，消费者将自动刷新；当前 Redis 通知不可用，将依赖定时刷新。",
        { exact: true },
      ),
    ).toBeVisible();
    await expect(page.getByTestId("config-row-MAX_TENANT_COUNT")).toContainText(
      "原值 5",
    );
  });

  await contract.step(contract.expectedIds("steps")[2], async () => {
    failSave = true;
    const input = page.getByRole("spinbutton", {
      name: "租户数量上限",
      exact: true,
    });
    await input.fill("9");
    await page.getByRole("button", { name: "保存修改", exact: true }).click();
    await page.getByRole("button", { name: "确认保存", exact: true }).click();
    await expect(input).toHaveValue("9");
    await expect(
      page.getByText("Server connection error, please try again later", {
        exact: true,
      }),
    ).toBeVisible();
    await page.getByRole("button", { name: "取消", exact: true }).click();
    await page
      .getByPlaceholder("搜索参数名称或环境变量键")
      .fill("MAX_TENANT_COUNT");
    await expect(input).toHaveValue("9");
    await page.getByPlaceholder("搜索参数名称或环境变量键").fill("");

    savedValues.MAX_TENANT_COUNT = 50;
    delayQuery = true;
    await page.getByRole("button", { name: "刷新", exact: true }).click();
    await expect.poll(() => Boolean(releaseQuery)).toBe(true);
    await input.fill("10");
    releaseQuery?.();
    await expect(input).toHaveValue("10");
    await expect(page.getByTestId("config-row-MAX_TENANT_COUNT")).toContainText(
      "原值 50",
    );

    await page.evaluate(() => {
      const testWindow = window as Window & {
        __systemConfigLeaveWarnings?: string[];
      };
      testWindow.__systemConfigLeaveWarnings = [];
      testWindow.confirm = (message) => {
        testWindow.__systemConfigLeaveWarnings?.push(String(message));
        return false;
      };
    });
    await page
      .getByRole("link", { name: "首页", exact: true })
      .evaluate((anchor: HTMLAnchorElement) => anchor.click());
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            (
              window as Window & {
                __systemConfigLeaveWarnings?: string[];
              }
            ).__systemConfigLeaveWarnings?.length,
        ),
      )
      .toBe(1);
    await expect(page).toHaveURL(/\/zh\/ops\/configuration$/);
    await expect(input).toHaveValue("10");
    await page.goBack();
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            (
              window as Window & {
                __systemConfigLeaveWarnings?: string[];
              }
            ).__systemConfigLeaveWarnings?.length,
        ),
      )
      .toBe(2);
    leaveWarnings.push(
      ...(await page.evaluate(
        () =>
          (
            window as Window & {
              __systemConfigLeaveWarnings?: string[];
            }
          ).__systemConfigLeaveWarnings ?? [],
      )),
    );
    expect(leaveWarnings[0]).toBe("存在未保存的修改，确定离开当前页面吗？");
    await expect(page).toHaveURL(/\/zh\/ops\/configuration$/);
    await expect(input).toHaveValue("10");
  });

  const assertionIds = contract.expectedIds("assertions");
  await contract.assertion(assertionIds[0], async () => {
    expect(deniedActorChecked).toBe(true);
    await expect(page.locator("[data-testid^='config-row-']")).toHaveCount(10);
    await expect(page.getByText("推荐", { exact: true })).toHaveCount(0);
    await expect(page.getByText("应用详情", { exact: true })).toHaveCount(0);
  });
  await contract.assertion(assertionIds[1], async () => {
    expect(writes[0]).toEqual({ MAX_TENANT_COUNT: 100 });
    expect(writes[1]).toEqual({ MAX_TENANT_COUNT: 5 });
    expect(writes[2]).toEqual({ MAX_TENANT_COUNT: 9 });
    expect(
      writes.every((change) =>
        Object.keys(change).every((key) => KEYS.includes(key)),
      ),
    ).toBe(true);
  });
  await contract.assertion(assertionIds[2], async () => {
    await expect(
      page.getByRole("spinbutton", { name: "租户数量上限", exact: true }),
    ).toHaveValue("10");
    expect(leaveWarnings).toEqual([
      "存在未保存的修改，确定离开当前页面吗？",
      "存在未保存的修改，确定离开当前页面吗？",
    ]);
    await expect(page.getByText("全部已生效", { exact: true })).toHaveCount(0);
  });
});
