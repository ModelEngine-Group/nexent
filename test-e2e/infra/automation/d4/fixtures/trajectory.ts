// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { Page, Request } from "playwright/test";

export const bodyChunkBytes = 64 * 1024;
export const archivedConversationId = "9223372036854775807";

export const modelInput = JSON.stringify(
  JSON.stringify({
    model: "DeepSeek",
    enable_thinking: false,
    temperature: 0,
    messages: [
      { role: "system", content: "### Storage instructions" },
      { role: "user", content: "| Policy |\\n| --- |\\n| Retention |" },
    ],
  }),
);

export const modelOutput = JSON.stringify({
  model: "DeepSeek",
  choices: [
    {
      index: 0,
      message: {
        role: "assistant",
        content: [
          "### Storage recommendation",
          "",
          "| Policy | Days |",
          "| --- | --- |",
          "| Keep records | 30 |",
        ].join("\\n"),
      },
      finish_reason: "stop",
    },
  ],
});

/** Owned HTTP boundary; the product page and its state/rendering remain real. */
export async function installTrajectoryFixture(
  page: Page,
  expectMock5xx: (request: Request, status: number) => void,
  base = process.env.NEXENT_BASE_URL || "http://localhost:3000",
  modelReferences?: Record<
    "input" | "output",
    {
      availability: "available";
      text: null;
      complete: false;
      content_id: string;
      byte_count: number;
      char_count: number;
    }
  >,
) {
  const state = {
    role: "OPS",
    trajectoryRequests: [] as URL[],
    records: [] as URL[],
    reads: [] as URL[],
    cleanups: [] as Record<string, unknown>[],
    writes: [] as string[],
    failure: "",
    contentExpired: false,
    availability: "available",
    delayedList: null as {
      id: string;
      wait: Promise<void>;
      release: () => void;
    } | null,
    delayedRead: null as {
      matches: (url: URL) => boolean;
      wait: Promise<void>;
      release: () => void;
    } | null,
    queriedTitles: new Map<string, string>(),
    archived: false,
    cleanupPaused: false,
    releaseCleanup: null as (() => void) | null,
    cleanupPartial: true,
    failCleanupContinuation: false,
    cleanupEmpty: false,
    multiRound: false,
    shortRoundCount: 0,
    segmentCount: 1,
    schedules: {} as Record<
      string,
      { enabled: boolean; retention_days: number }
    >,
    scheduleSaves: [] as Record<string, unknown>[],
    scheduleFailure: false,
  };
  const body = (text: string, complete = true) => ({
    availability: "available",
    text,
    complete,
    content_id: "signed-content",
    byte_count: complete ? Buffer.byteLength(text) : bodyChunkBytes + 3,
    char_count: complete ? text.length : bodyChunkBytes + 1,
  });
  const makeNode = (
    id: string,
    parent_id: string | null,
    kind: string,
    name: string,
    offset = 0,
  ) => ({
    id,
    parent_id,
    display_trace_id: parent_id ? id : "9223372036854775806",
    kind,
    name,
    agent_version_no:
      kind !== "agent"
        ? null
        : id === "root"
          ? 3
          : id === "storage"
            ? 2
            : id === "security"
              ? 0
              : null,
    agent_version_name: null,
    status: "completed",
    started_at: new Date(
      Date.parse("2026-11-10T01:00:00Z") + offset,
    ).toISOString(),
    finished_at: "2026-11-10T01:00:02Z",
    duration_ms: 2000 - offset,
    usage:
      kind === "tool" || kind === "phase"
        ? null
        : { input: 100, output: 20, total: 120, complete: true },
    ttft_ms: kind === "model" ? 0 : null,
    throughput: kind === "model" ? 10 : null,
    direct_child_count: parent_id ? 0 : 3,
    model_call_count: kind === "agent" ? 1 : null,
    tool_call_count: kind === "agent" ? 1 : null,
    model: kind === "model" ? "DeepSeek" : null,
    user: "Owner",
    user_id: "owner",
    attributes:
      id === "root" || id === "storage"
        ? { "nexent.core_type": "jiuwen" }
        : id === "security"
          ? { "nexent.core_type": "smolagents" }
          : {},
    source: { trace_id: "native", span_id: id, export_seq: "1" },
    input: body("private preview", false),
    output: body("retention_days: 30"),
    reasoning:
      kind === "model"
        ? body("Returned reasoning")
        : { ...body(""), availability: "not_returned", text: null },
  });
  const nodes = [
    makeNode("root", null, "agent", "Friday"),
    makeNode("storage", "root", "agent", "存储设计", 500),
    {
      ...makeNode("model", "storage", "model", "DeepSeek", 700),
      input: modelReferences?.input ?? body(modelInput),
      output: modelReferences?.output ?? body(modelOutput),
      reasoning: body(
        JSON.stringify([
          { type: "text", text: "**Compare retention policies**" },
        ]),
      ),
    },
    makeNode("tool", "storage", "tool", "policy.check", 900),
    makeNode("security", "root", "agent", "安全审查", 500),
    makeNode("capacity", "root", "agent", "容量规划", 500),
    makeNode("prepare", "root", "phase", "agent.prepare", 0),
    makeNode("memory", "prepare", "phase", "memory.presearch", 20),
    makeNode("execute", "root", "tool", "python_interpreter", 40),
    makeNode("sandbox", "execute", "phase", "agent.sandbox.initialize", 50),
    {
      ...makeNode("python-call", "execute", "phase", "code.execute", 1700),
      duration_ms: 125,
    },
    {
      ...makeNode("read-skill", "storage", "tool", "read_skill_md", 1800),
      duration_ms: 17.09,
    },
  ];
  const fullSegment = [
    ...nodes,
    ...Array.from({ length: 500 - nodes.length }, (_, index) =>
      makeNode(`filler-${index}`, "root", "tool", `Sample tool ${index}`),
    ),
  ];
  const row = {
    tenant_id: "tenant",
    tenant_name: "Fixture Tenant",
    user_id: "owner",
    user_name: "Owner",
    conversation_id: "9223372036854775806",
    conversation_title: "并行轨迹评估",
    round_count: 1,
    execution_count: 1,
    matching_execution_count: 1,
    trajectory_id: "execution",
    root_agent_id: "12",
    root_agent_name: "Friday",
    root_agent_version_no: 3,
    root_agent_version_name: null,
    models: ["DeepSeek"],
    status: "success",
    business_status: "completed",
    availability: "available",
    started_at: "2026-11-10T01:00:00Z",
    finished_at: "2026-11-10T01:00:02Z",
    duration_ms: 2000,
    usage: { input: 100, output: 20, total: 120, complete: true },
    coverage: { complete: true },
  };
  const percentiles = {
    p50_ms: 2000,
    p90_ms: 2000,
    p99_ms: 2000,
    sample_count: 1,
  };
  await page.context().addCookies([
    {
      name: "nexent_token_expires_at",
      value: String(Math.floor(Date.now() / 1000) + 3600),
      url: new URL(base).origin,
    },
  ]);
  await page.addInitScript(() => {
    localStorage.setItem(
      "user_info",
      JSON.stringify({
        id: "administrator",
        email: "fixture@example.test",
        role: "OPS",
        tenantId: "tenant",
      }),
    );
  });
  await page.route("**/api/**", async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = url.pathname.replace(/^.*\/api\//, "/api/");
    let data: unknown = {};
    if (path.includes("/trajectory/")) state.trajectoryRequests.push(url);
    if (path.includes("/trajectory/") && !["OPS", "SU"].includes(state.role)) {
      await route.fulfill({
        status: 403,
        json: { detail: { code: "administrator_required" } },
      });
      return;
    }
    const delayed = state.delayedRead;
    if (delayed?.matches(url)) await delayed.wait;
    if (path.endsWith("/trajectory/cleanup/schedule")) {
      if (request.method() === "PUT") {
        const payload = request.postDataJSON();
        state.scheduleSaves.push(payload);
        if (state.scheduleFailure) {
          const status = 503;
          expectMock5xx(request, status);
          await route.fulfill({
            status,
            json: { detail: { code: "query_unavailable" } },
          });
          return;
        }
        for (const tenant of payload.all_tenants
          ? ["tenant", "other"]
          : [payload.tenant_id]) {
          state.schedules[tenant] = {
            enabled: payload.enabled,
            retention_days: payload.retention_days,
          };
        }
      }
      const tenant =
        request.method() === "PUT"
          ? request.postDataJSON().tenant_id
          : url.searchParams.get("tenant_id");
      data = {
        tenant_id: tenant,
        ...(state.schedules[tenant] ?? { enabled: true, retention_days: 30 }),
        cleanup_time: "00:00",
        timezone: "Asia/Shanghai",
      };
      const allTenants =
        request.method() === "PUT"
          ? request.postDataJSON().all_tenants
          : url.searchParams.get("all_tenants") === "true";
      if (allTenants) {
        const policies = ["tenant", "other"].map(
          (id) => state.schedules[id] ?? { enabled: true, retention_days: 30 },
        );
        const mixed =
          JSON.stringify(policies[0]) !== JSON.stringify(policies[1]);
        data = {
          ...(data as object),
          tenant_id: null,
          all_tenants: true,
          mixed,
          tenant_count: 2,
          ...(mixed ? { enabled: true, retention_days: 30 } : policies[0]),
        };
      }
    } else if (path.endsWith("/trajectory/records")) {
      state.records.push(url);
      const facet = url.searchParams.get("facet");
      const facetSearch = url.searchParams.get("search");
      const idQuery = url.searchParams.get("conversation_query") ?? url.searchParams.get("id_query");
      const delayed = state.delayedList;
      if (!facet && delayed && delayed.id === idQuery) await delayed.wait;
      const title = idQuery ? state.queriedTitles.get(idQuery) : undefined;
      const owner = url.searchParams.get("target_user_id");
      const recordedRow = {
        ...row,
        ...(state.multiRound || state.shortRoundCount
          ? {
              round_count: state.shortRoundCount || 2,
              execution_count: state.shortRoundCount || 2,
            }
          : {}),
        ...(owner === "alternate-owner"
          ? { user_id: owner, user_name: "Alternate Owner" }
          : {}),
        conversation_title: title ?? row.conversation_title,
        availability: state.availability,
        status:
          state.availability === "available" ? row.status : state.availability,
        usage: state.availability === "available" ? row.usage : null,
      };
      const includeArchived = !idQuery && state.archived;
      data = facet
        ? {
            items: [
              {
                id:
                  facet === "tenants"
                    ? "tenant"
                    : facet === "users"
                      ? "owner"
                      : facet === "agents"
                        ? "12"
                        : row.conversation_id,
                name:
                  facet === "tenants"
                    ? "Fixture Tenant"
                    : facet === "users"
                      ? "Owner"
                      : facet === "agents"
                        ? "Friday"
                        : row.conversation_title,
                tenant_id: "tenant",
                tenant_name: "Fixture Tenant",
              },
              ...(facet === "users"
                ? [
                    {
                      id: "alternate-owner",
                      name: "Alternate Owner",
                      tenant_id: "tenant",
                      tenant_name: "Fixture Tenant",
                    },
                  ]
                : []),
            ],
            next_cursor: null,
          }
        : {
            as_of: "2026-11-10T01:00:00Z",
            items: includeArchived
              ? [
                  recordedRow,
                  {
                    ...row,
                    conversation_id: archivedConversationId,
                    conversation_title: "Newly archived execution",
                    root_agent_name: "Archive assistant",
                    trajectory_id: "archived-execution",
                  },
                ]
              : [recordedRow],
            total: 25,
            page: Number(url.searchParams.get("page") || 1),
            page_size: Number(url.searchParams.get("page_size") || 10),
            summary: {
              scope_type: "tenant",
              scope_id: "tenant",
              computed_at: "2026-11-13T01:00:00Z",
              source_revision: 4,
              computed_revision: 3,
              conversation_count: 20,
              duration: { ...percentiles, mean_ms: 2000 },
              conversation_duration: percentiles,
              ttft: { ...percentiles, p50_ms: 0 },
              complete: true,
              coverage: { complete: true },
            },
          };
      if (facet === "models") {
        data = {
          items: ["DeepSeek", "Qwen,Plus"].map((id) => ({
            id,
            name: id,
            tenant_id: "tenant",
          })),
          next_cursor: null,
        };
      }
      if (facet === "users" && facetSearch) {
        data = {
          items: [
            {
              id: `searched:${facetSearch}`,
              name: facetSearch,
              tenant_id: "tenant",
              tenant_name: "Fixture Tenant",
            },
          ],
          next_cursor: null,
        };
      }
    } else if (
      state.shortRoundCount &&
      /\/trajectory\/conversations\/[^/]+(?:\/snapshot)?$/.test(path)
    ) {
      state.reads.push(url);
      const snapshot = path.endsWith("/snapshot");
      const round = Number(
        snapshot
          ? url.searchParams.get("trajectory_id")
          : url.searchParams.get("cursor") || 1,
      );
      const empty = round % 2 === 0;
      const root = {
        ...makeNode("root", null, "agent", `Round ${round}`),
        input: body(`Question ${round}`),
        direct_child_count: 0,
        model_call_count: 0,
        tool_call_count: 0,
      };
      data = snapshot
        ? {
            snapshot_id: `snapshot-${round}`,
            trajectory_id: String(round),
            conversation_id: row.conversation_id,
            nodes: empty ? [] : [root],
            context_nodes: [],
            root_node_id: empty ? null : root.id,
            next_cursor: null,
            coverage: { complete: !empty },
            scope: {
              kind: "execution",
              complete: true,
              aggregates: "execution_subtree",
            },
          }
        : {
            snapshot_id: "conversation-snapshot",
            conversation_id: row.conversation_id,
            availability: "available",
            coverage: { complete: false },
            active_execution_count: 0,
            executions: [
              {
                trajectory_id: String(round),
                round_no: round,
                turn_no: round,
                root_agent_id: row.root_agent_id,
                root_agent_version_no: row.root_agent_version_no,
                root_agent_version_name: null,
                matches_filters: true,
                availability: empty ? "partial" : "available",
                business_status: empty ? "failed" : "completed",
              },
            ],
            next_cursor:
              round < state.shortRoundCount ? String(round + 1) : null,
          };
    } else if (/\/trajectory\/conversations\/[^/]+$/.test(path)) {
      state.reads.push(url);
      const archived = path.endsWith(`/${archivedConversationId}`);
      const second = url.searchParams.get("cursor") === "second-round";
      data = {
        snapshot_id: archived
          ? "archive-conversation-snapshot"
          : "conversation-snapshot",
        conversation_id: archived
          ? archivedConversationId
          : row.conversation_id,
        availability: state.availability,
        coverage: { complete: true },
        active_execution_count: 0,
        executions: [
          {
            trajectory_id: archived
              ? "archived-execution"
              : second
                ? "execution-2"
                : "execution",
            round_no: second ? 2 : 1,
            turn_no: second ? 2 : 1,
            root_agent_id: "12",
            root_agent_version_no: 3,
            root_agent_version_name: null,
            business_status: second ? "completed" : "failed",
            availability: state.availability,
            matches_filters: true,
          },
        ],
        next_cursor:
          state.multiRound && !second && !archived ? "second-round" : null,
      };
    } else if (path.endsWith("/snapshot")) {
      state.reads.push(url);
      if (state.failure) {
        const status =
          state.failure === "content_expired"
            ? 410
            : state.failure === "storage_unavailable"
              ? 503
              : 409;
        if (status === 503) expectMock5xx(request, status);
        await route.fulfill({
          status,
          json: { detail: { code: state.failure } },
        });
        return;
      }
      const segment = Number(
        url.searchParams.get("cursor")?.replace("segment-", "") ?? 0,
      );
      const second = url.searchParams.get("trajectory_id") === "execution-2";
      const archived =
        url.searchParams.get("trajectory_id") === "archived-execution";
      data = {
        snapshot_id: archived ? "archive-snapshot" : "snapshot",
        conversation_id: archived
          ? archivedConversationId
          : row.conversation_id,
        trajectory_id: archived
          ? "archived-execution"
          : second
            ? "execution-2"
            : row.trajectory_id,
        root_node_id: "root",
        nodes:
          second || archived
            ? [
                makeNode(
                  "root",
                  null,
                  "agent",
                  archived ? "Archive assistant" : "重试成功",
                ),
              ]
            : segment
              ? [
                  makeNode(
                    `later-${segment}`,
                    "root",
                    "tool",
                    `Later tool ${segment}`,
                  ),
                ]
              : state.segmentCount > 1
                ? fullSegment
                : nodes,
        context_nodes: segment ? [nodes[0]] : [],
        next_cursor:
          second || archived || segment >= state.segmentCount
            ? null
            : `segment-${segment + 1}`,
        coverage: { complete: true },
        scope: {
          kind: "execution",
          complete: false,
          aggregates: "execution_subtree",
        },
      };
    } else if (path.includes("/contents/")) {
      state.reads.push(url);
      if (state.contentExpired) {
        await route.fulfill({
          status: 410,
          json: { detail: { code: "content_expired" } },
        });
        return;
      }
      const offset = Number(url.searchParams.get("offset") || 0);
      data = {
        text: offset === 0 ? "a".repeat(bodyChunkBytes) : "终",
        offset,
        next_offset: offset === 0 ? bodyChunkBytes : bodyChunkBytes + 3,
        complete: offset > 0,
        byte_count: bodyChunkBytes + 3,
        char_count: bodyChunkBytes + 1,
        offset_unit: "utf8_bytes",
      };
    } else if (path.endsWith("/trajectory/cleanup")) {
      const payload = request.postDataJSON();
      state.cleanups.push(payload);
      if (payload.cursor && state.failCleanupContinuation) {
        await route.abort("failed");
        return;
      }
      if (state.cleanupPaused)
        await new Promise<void>((resolve) => {
          state.releaseCleanup = resolve;
        });
      state.releaseCleanup = null;
      data = {
        cutoff_at: "2026-11-03T01:00:00Z",
        scanned_runs: state.cleanupEmpty ? 0 : 2,
        deleted_runs: state.cleanupEmpty ? 0 : 1,
        deleted_bytes: state.cleanupEmpty ? 0 : 100,
        skipped_active: 0,
        pending_runs: payload.cursor && state.cleanupPartial ? 1 : 0,
        failed_runs: payload.cursor && state.cleanupPartial ? 1 : 0,
        next_cursor:
          payload.cursor || state.cleanupEmpty ? null : "cleanup-next",
        done: !!payload.cursor || state.cleanupEmpty,
      };
    } else if (path.endsWith("/user/current_user_info")) {
      await route.fulfill({
        json: {
          data: {
            user: {
              user_id: "administrator",
              user_email: "fixture@example.test",
              tenant_id: "tenant",
              user_role: state.role,
              roles: [state.role],
              group_ids: [],
              permissions: [],
              accessiblePages: [
                "/",
                ...(["OPS", "SU"].includes(state.role)
                  ? ["/observability"]
                  : []),
              ],
            },
          },
        },
      });
      return;
    } else if (path.endsWith("/tenant_config/deployment_version")) {
      await route.fulfill({
        json: {
          deployment_version: "full",
          app_version: "fixture",
          status: "success",
        },
      });
      return;
    } else if (path.endsWith("/user/session")) {
      data = {};
    } else if (path.includes("groups") || path.includes("notifications")) {
      data = [];
    } else if (request.method() !== "GET") state.writes.push(path);
    await route.fulfill({ json: { code: 0, message: "success", data } });
  });
  return state;
}
