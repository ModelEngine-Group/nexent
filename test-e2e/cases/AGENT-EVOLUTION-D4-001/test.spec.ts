// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { execFileSync } from "node:child_process";
import { buffer } from "node:stream/consumers";
import { expect, type Locator, type Route } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import { installTrajectoryFixture } from "../../infra/automation/d4/fixtures/trajectory";
import { prepareWorkbench } from "../../infra/automation/d4/fixtures/workbench-controls";

const id = "AGENT-EVOLUTION-D4-001";
const history = {
  conversation_id: 42,
  conversation_title: "月报",
  agent_id: 7,
  create_time: Date.now(),
  update_time: Date.now(),
};
const user = {
  user_id: "administrator",
  user_email: "user@example.test",
  tenant_id: "tenant",
  user_role: "OPS",
  roles: ["OPS", "DEV"],
  group_ids: [],
  permissions: ["agent:create", "skill:create"],
  accessiblePages: [
    "/",
    "/agents",
    "/workbench",
    "/newchat",
    "/evolution",
    "/evaluation",
    "/observability",
  ],
};
const before = "分币种统计",
  after = "先换算再按币种汇总";
const first = {
  component: "prompt",
  field_path: "agent_info.prompt",
  before,
  after,
};
const second = {
  component: "tool_description",
  field_path: "description",
  name: "查询流水",
  binding_id: 7,
  tool_id: 5,
  before: "查询",
  after: "按分返回金额",
};
const skill = {
  component: "skill_content",
  field_path: "content",
  name: "退款核对",
  binding_id: 6,
  skill_id: 9,
  before: "扣除退款",
  after: "按退款编号去重",
};
const scope = [
  "prompt",
  "skill_description",
  "skill_content",
  "skill_script",
  "tool_description",
  "tool_parameter_description",
  "tool_config",
];
const cases = [41, 42].map((i, n) => ({
  evaluation_set_case_id: i,
  agent_evaluation_case_id: i + 100,
  inputs: { query: n ? "正常月报" : "月报错题" },
  label: { answer: n ? "120 CNY" : "100 USD、20 CNY" },
  actual: "120 CNY",
  score: n,
  pass_status: n ? "pass" : "fail",
  status: "COMPLETED",
}));
const report = {
  agent_evaluation_id: 18,
  agent_id: 12,
  agent_name: "财务助手",
  agent_version_no: 7,
  evaluation_set_id: 23,
  evaluation_set_name: "月报集",
  evaluator_config: { evaluator_ids: [11] },
  progress_total: 2,
  progress_done: 2,
  status: "COMPLETED",
  pass_count: 1,
  fail_count: 1,
  score_overall: 0.5,
};
function source(index: number) {
  return {
    conversation_id: history.conversation_id,
    assistant_message_id: 101 + index * 2,
    reply_revision: 1,
    feedback_revision: 2,
  };
}
function records(url: URL) {
  const q = url.searchParams;
  const agent = q.get("agent_id");
  if (q.get("facet"))
    return {
      items: [
        { id: "12", name: "财务助手", tenant_id: "tenant" },
        { id: "13", name: "备用助手", tenant_id: "tenant" },
      ],
      next_cursor: null,
    };
  const size = Number(q.get("page_size") || 10),
    page = Number(q.get("page") || 1);
  const entries = Array.from({ length: 11 }, (_, i) => {
    const replies = (i === 0 ? [0, 1, 2] : [i + 2])
      .map((n) => ({
        source: { ...source(n), conversation_id: history.conversation_id + i },
        root_agent_id: "12",
        agent_version_no: n === 2 ? 8 : 7,
        opinion_flag: n === 2 ? "Y" : "N",
        has_comment: true,
        execution_count: n ? 1 : 2,
        segments: n === 0 ? [1, 2].map((turn_no) => ({
          trajectory_id: "segment-" + turn_no, turn_no,
          agent_id: "12", agent_version_no: 7,
          status: turn_no === 1 ? "error" : "success",
          started_at: "2026-11-10T01:00:00Z",
        })) : undefined,
        question_preview: "月报问题 " + n,
        answer_preview: "120 CNY",
        comment_preview: "按币种分别汇总",
        started_at:
          n === 0
            ? "2026-11-10T01:00:00Z"
            : n === 1
              ? "2026-11-16T01:00:00Z"
              : "2026-11-04T01:00:00Z",
      }))
      .filter(
        (r) =>
          (!q.get("agent_version_no") ||
            Number(q.get("agent_version_no")) === r.agent_version_no) &&
          (!q.get("opinion") || q.get("opinion") === r.opinion_flag) &&
          (!q.has("has_comment") ||
            q.get("has_comment") === String(r.has_comment)) &&
          (!q.has("reply_started_from") ||
            Date.parse(r.started_at) >=
              Date.parse(q.get("reply_started_from")!)) &&
          (!q.has("reply_started_to") ||
            Date.parse(r.started_at) <=
              Date.parse(q.get("reply_started_to")!)) &&
          agent !== "13",
      );
    return {
      conversation_id: String(history.conversation_id + i),
      conversation_title: "十一月月报 " + i,
      round_count: 3,
      execution_count: 4,
      tenant_id: "tenant",
      user_id: "owner",
      user_name: "Owner",
      trajectory_id: "execution",
      root_agent_id: "12",
      root_agent_name: "财务助手",
      root_agent_version_no: 8,
      models: ["DeepSeek"],
      status: "success",
      business_status: "completed",
      availability: "available",
      started_at: "2026-11-10T01:00:00Z",
      finished_at: "2026-11-10T01:00:02Z",
      duration_ms: 2000,
      usage: { input: 10, output: 20, total: 30, complete: true },
      coverage: { complete: true },
      matched_replies: replies,
    };
  }).filter((r) => r.matched_replies.length);
  const typical = { p50_ms: 500, p95_ms: 1000, mean_ms: 600, sample_count: 10 };
  return {
    page,
    page_size: size,
    total: entries.length,
    matched_reply_count: entries.reduce(
      (s, r) => s + r.matched_replies.length,
      0,
    ),
    agent_version_options:
      agent === "12" ? [8, 7] : agent === "13" ? [7, 6] : [],
    items: entries.slice((page - 1) * size, page * size),
    summary: {
      scope_type: "tenant",
      scope_id: "tenant",
      computed_at: "2026-11-10T01:00:00Z",
      conversation_count: 11,
      duration: typical,
      conversation_duration: typical,
      ttft: typical,
      complete: true,
      coverage: { complete: true },
    },
  };
}

journey(id, async (ctx) => {
  const { page, contract } = ctx;
  // D4 checks the unfiltered conversation request and byte-for-byte delivery.
  // Keep the HTTP fixture independent of the server's filesystem and OS locks.
  const fullRow = records(new URL("https://fixture.invalid/")).items[0];
  const completeZip = execFileSync(
    process.env.FIXED_TEST_PYTHON!,
    [
      "-c",
      `import io, json, sys, zipfile
row = json.load(sys.stdin.buffer)
output = io.BytesIO()
with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
    archive.writestr("meta.json", json.dumps(row))
    for reply in row["matched_replies"]:
        archive.writestr(str(reply["source"]["assistant_message_id"]) + ".json", json.dumps(reply))
sys.stdout.buffer.write(output.getvalue())`,
    ],
    { input: JSON.stringify(fullRow) },
  );
  const conversationPath = `/trajectory/conversations/${history.conversation_id}`;
  const archiveRequests: URL[] = [];
  const goto = (path: string) =>
    page.goto(process.env.NEXENT_BASE_URL + "/zh" + path);
  const btn = (name: string | RegExp) =>
    page.getByRole("button", { name, exact: typeof name === "string" });
  const box = (name: string) =>
    page.getByRole("checkbox", { name, exact: true });
  const select = async (locator: Locator, option: string | RegExp) => {
    await locator.click();
    await page
      .locator(".ant-select-dropdown:visible .ant-select-item-option")
      .filter({ hasText: option })
      .first()
      .click();
  };
  const confirm = async () =>
    page.locator(".ant-modal:visible .ant-btn-primary").last().click();
  const download = async (trigger: () => Promise<void>) => {
    const wait = page.waitForEvent("download", { timeout: 20000 });
    await trigger();
    const file = await wait;
    try {
      return JSON.parse((await buffer(await file.createReadStream())).toString("utf8"));
    } finally {
      await file.delete();
    }
  };
  const recordQueries: URLSearchParams[] = [];
  const requests: Array<{ path: string; body: any }> = [];
  const called = (path: string) => requests.filter((c) => c.path === path);
  const traceCases = () =>
    called("/evaluation-sets/trace-import")
      .filter(({ body }) => body.evaluation_set_id === 24)
      .flatMap(({ body }) => body.cases.map((row: any, i: number) => ({
        ...row, evaluation_set_case_id: 51 + i,
      })));
  let feedback: any = {},
    readOnly = false;
  const approved = new Map<number, number>(),
    released = new Map<number, number>();
  const started = new Map<
    number,
    { title: string; case_ids?: number[]; focus_case_ids?: number[] }
  >();
  const evaluationScope = (n: number) => {
    const input = started.get(n);
    const available = n === 82 ? 11 : n === 84 ? 3 : cases.length;
    return {
      available_case_count: available,
      case_count: input?.case_ids?.length ?? available,
      focus_case_count: input?.focus_case_ids?.length ?? 0,
    };
  };
  const task = (n: number, detail = false) => {
    const multi = n === 82,
      rows = multi
        ? [first, { ...second, after: "重复换算" }, second, skill]
        : n === 83
          ? [first]
          : [first, second, skill];
    const aid = approved.get(n),
      version = released.get(n);
    const attempts = rows.map((d, i) => {
      const reject = multi ? i === 1 : i === 2;
      const cid = n * 10 + i + 1,
        parent = multi && i === 2 ? cid - 2 : cid - 1;
      return {
        attempt_id: cid,
        attempt_no: i + 1,
        candidate_id: cid,
        parent_id: i ? parent : null,
        result: reject ? "REJECTED" : "ACCEPTED",
        phase: "FULL_EVAL",
        candidate_status: reject
          ? "REJECTED"
          : cid === aid
            ? version
              ? "PUBLISHED"
              : "APPROVED"
            : "VALIDATED",
        reason: reject ? "baseline_regression" : undefined,
        report_evaluation_id: cid + 100,
        component: d.component,
        diagnosis_category: "control",
        diagnosis: "错误地合并了多币种金额",
        recommended_action: "先核对币种",
        rationale: "修改已授权对象",
        expected_behavior: "按币种分别汇总",
      };
    });
    return {
      task_id: n,
      title: multi ? "退款去重" : started.get(n)?.title,
      evaluation_scope: detail ? evaluationScope(n) : undefined,
      kind: "offline",
      agent_id: 12,
      agent_name: "财务助手",
      agent_version_no: 7,
      base_version: 7,
      production_version: version || 7,
      scope_mode: "auto",
      resolved_components: scope.slice(0, -1),
      status: "COMPLETED",
      display_status: version
        ? "published"
        : aid
          ? "pending_publish"
          : "pending_review",
      candidate_count: rows.length,
      display_candidate_id: aid ?? n * 10 + (multi ? 4 : Math.min(rows.length, 2)),
      selected_candidate_id: n * 10 + (multi ? 4 : Math.min(rows.length, 2)),
      approved_candidate_id: aid,
      candidate_actions: readOnly || version ? [] : aid ? ["publish"] : ["approve"],
      actions: [],
      attempts,
      release: version
        ? { agent_version_no: version, skill_id: multi ? 55 : undefined }
        : undefined,
      source_summary: n === 84
        ? { evaluation_set_id: 24, evaluation_set_name: "币种复核集" }
        : { evaluation_set_id: 23, evaluation_set_name: "月报集" },
    };
  };
  const candidate = (cid: number) => {
    const n = Math.floor(cid / 10),
      i = (cid % 10) - 1,
      t = task(n),
      a = t.attempts[i];
    const change =
      n === 82
        ? [first, { ...second, after: "重复换算" }, second, skill][i]
        : [first, second, skill][i];
    const status = a.candidate_status;
    const total = evaluationScope(n).case_count;
    const permitted =
      readOnly || t.release || cid !== t.display_candidate_id
        ? []
        : t.approved_candidate_id
          ? t.approved_candidate_id === cid
            ? ["publish"]
            : []
          : status === "VALIDATED"
            ? ["trial", "approve", "reject"]
            : [];
    return {
      candidate_id: cid,
      task_id: n,
      attempt_id: cid,
      parent_id: a.parent_id,
      status,
      approved_target:
        status === "APPROVED"
          ? { kind: "agent_version", agent_id: 12, base_version: 7 }
          : undefined,
      content_digest: "candidate-" + cid,
      actions: permitted,
      delta: change,
      release: t.release,
      reason: a.reason,
      cumulative_diff:
        i === 0 ? [first] : i === 3 ? [first, {...second,origin:t.attempts[2]}, {...skill,origin:t.attempts[3]}] : [first, change],
      validation: {
        before_passed: n === 82 ? 6 : total - 1,
        after_passed:
          n === 82 ? (a.reason ? 4 : 10) : total - (a.reason ? 1 : 0),
        total,
        report_evaluation_id: cid + 100,
        improvements: [41],
        regressions: a.reason ? [42] : [],
      },
    };
  };
  const handle = async (route: Route) => {
    const req = route.request(),
      url = new URL(req.url()),
      path = url.pathname.replace(/^.*\/api\//, "/"),
      body = req.postData() ? req.postDataJSON() : {};
    const send = (json: any, status = 200) => route.fulfill({ json, status });
    const ok = (data: any) => send({ code: 0, data });
    if (req.method() !== "GET") requests.push({ path, body });
    if (path === "/agent-evaluations/912") {
      return ok({
        ...report,
        agent_evaluation_id: 912,
        evaluator_config: {
          ...report.evaluator_config,
          evolution: { candidate_id: 812, task_id: 81, phase: "FULL_EVAL" },
        },
      });
    }
    if (path === "/agent-evaluations/912/cases") {
      return ok({
        total: 2,
        items: cases.map((c) => ({
          ...c,
          predict: {
            answer: "120 CNY",
            evolution: { case_id: c.evaluation_set_case_id, status: "VALID" },
          },
        })),
      });
    }
    if (path === "/user/current_user_info") return ok({ user });
    if (path === `/conversation/${history.conversation_id}`)
      return ok([
        {
          ...history,
          chat_mode: "execution",
          workbench_config: {
            schema_version: 4,
            mode: "generic_chat",
            agent_mounts: [],
            skill_mounts: [],
          },
          runtime_metadata: {},
          runtime_metadata_version: 1,
          workbench_config_version: 3,
          next_cursor: url.searchParams.has("cursor") ? null : "older",
          message: (url.searchParams.get("cursor") === "older" ? [101] : [103]).flatMap((key) => {
            const i = key === 101 ? 0 : 1;
            return [
            {
              role: "user",
              message_id: key - 1,
              message_index: i * 2,
              message: "月报问题 " + i,
            },
            {
              role: "assistant",
              message_id: key,
              message_index: i * 2 + 1,
              reply_revision: 1,
              feedback_revision: 0,
              status: "completed",
              source_run_id: String(key).padStart(32, "0"),
              ...(key === 101 ? feedback : {}),
              message: [{ type: "final_answer", content: "月报答案 " + i }],
            },
            ];
          }),
        },
      ]);
    if (path === "/conversation/message/update_opinion") {
      feedback = {
        opinion_flag: body.opinion,
        comment: body.comment ?? null,
        feedback_revision: (feedback.feedback_revision ?? 0) + 1,
      };
      return ok({});
    }
    if (path === "/trajectory/records") {
      if (!url.searchParams.has("facet")) recordQueries.push(url.searchParams);
      return ok(records(url));
    }
    if (path === conversationPath)
      return ok({
        snapshot_id: "conversation-snapshot",
        conversation_id: String(history.conversation_id),
        availability: "available",
        coverage: { complete: true },
        active_execution_count: 0,
        executions: [
          {
            round_no: 1,
            turn_no: 1,
            business_status: "completed",
            availability: "available",
            trajectory_id: "execution",
            root_agent_id: "12",
            root_agent_version_no: 7,
            matches_filters: true,
            source: source(0),
          },
        ],
        next_cursor: null,
      });
    if (path === conversationPath + "/export" && req.method() === "POST") {
      archiveRequests.push(url);
      return route.fulfill({
        contentType: "application/zip",
        body: completeZip,
      });
    }
    if (path === "/evaluation-sets/trace-preview")
      return send({
        missing: [],
        drafts: body.sources.map((source: any, i: number) => ({
          source,
          agent_id: 12,
          agent_version_no: 7,
          inputs: { query: "月报问题 " + i, attachment_refs: ["summary.csv"] },
          label: { answer: "" },
          answer: "120 CNY",
          comment: "按币种分别汇总",
          duplicate: body.evaluation_set_id === 23 && i === 0,
          session_id: "trace-" + source.conversation_id,
          turn_order: i + 1,
        })),
      });
    if (path === "/evaluation-sets/trace-import")
      return send({
        evaluation_set_id: body.evaluation_set_id,
        added_case_ids: body.evaluation_set_id === 24 ? [51, 52] : [41],
        skipped_sources: [],
      });
    if (path === "/evaluation-sets")
      return ok([
        { evaluation_set_id: 23, name: "月报集", case_count: 2 },
        { evaluation_set_id: 24, name: "币种复核集", case_count: 1 + traceCases().length },
      ]);
    if (path === "/evaluation-sets/24/cases") {
      const items = [{ ...cases[1], evaluation_set_case_id: 50 }, ...traceCases()];
      return send({ code: 0, data: items, total: items.length });
    }
    if (path === "/evaluation-sets/23/cases") {
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const limit = Number(url.searchParams.get("limit") ?? cases.length);
      return send({
        code: 0,
        data: cases.slice(offset, offset + limit),
        total: cases.length,
      });
    }
    if (path === "/evaluators")
      return ok([{ evaluator_id: 11, name: "金额核对", status: "PUBLISHED" }]);
    if (path === "/agent/published_list")
      return send([
        { agent_id: 12, display_name: "财务助手", name: "finance" },
      ]);
    if (path === "/agent/12/versions")
      return send({
        items: [8, 7, 6].map((version_no) => ({
          version_no,
          version_name: "月报",
        })),
        total: 3,
      });
    if (/^\/agent-evaluations\/\d+$/.test(path))
      return ok({ ...report, agent_evaluation_id: +path.split("/").at(-1)! });
    if (path.endsWith("/cases")) return ok({ items: cases, total: 2 });
    if (
      path.endsWith("/schemas") ||
      path.endsWith("/annotation-schemas") ||
      path.endsWith("/annotations")
    )
      return ok([]);
    if (path.endsWith("/stats")) return ok({});
    if (path === "/evolution/tasks/preview") {
      const available = body.evaluation_set_id === 24 ? 1 + traceCases().length : cases.length;
      const count = body.case_ids?.length ?? available;
      const active = scope.filter(
        (c) =>
          (body.agent_version_no !== 6 || !c.startsWith("tool")) &&
          (body.components?.includes(c) ?? true),
      );
      return send({
        config_digest: "d-" + requests.length,
        can_start: !!active.length,
        reasons: [],
        component_options: scope.map((component) => ({
          component,
          available:
            body.agent_version_no !== 6 || !component.startsWith("tool"),
          target_count: 1,
        })),
        resolved_components: active,
        source_case_count: body.source_evaluation_id ? cases.length : null,
        available_case_count: available,
        case_count: count,
        prefix_case_ids: [],
        baseline_runs: count,
        run_estimate: 7 * count,
        core: "jiuwen",
        runtime_build: "controlled",
      });
    }
    if (path === "/evolution/tasks") {
      if (req.method() === "POST") {
        const task_id = body.evaluation_set_id === 24 ? 84 : body.title === "月报部分评测" ? 83 : 81;
        started.set(task_id, body);
        return send({ task_id, status: "QUEUED" }, 202);
      }
      const tasks =
        url.searchParams.has("conversation_id") ||
        url.searchParams.get("kind") === "online"
          ? []
          : [82, ...started.keys()].map((n) => task(n));
      return send({
        items: tasks,
        total: tasks.length,
        pending_count: tasks.length,
      });
    }
    if (path.startsWith("/evolution/tasks/"))
      return send(task(+path.split("/")[3], true));
    if (path.startsWith("/evolution/candidates/")) {
      const cid = +path.split("/")[3],
        n = Math.floor(cid / 10);
      if (path.endsWith("/approve")) approved.set(n, cid);
      if (path.endsWith("/publish")) released.set(n, n === 81 ? 8 : 9);
      return send(candidate(cid));
    }
    return route.fallback();
  };
  const setup = () => page.route("**/api/**", handle);
  const navigate = async (path: string) => {
    await goto(path);
    await expect(page.locator("body")).not.toContainText("Application error");
  };
  const selected = async (n: number) =>
    expect(page.getByText(new RegExp("已选 " + n + " 条"))).toBeVisible();
  const checkOnly = async () => expect(btn(/晋升 C/)).toHaveCount(0);
  const open = async (name: string) => {
    const row = page.getByRole("row").filter({ hasText: name });
    await expect(row.getByRole("button", { name: "优化产物" })).toHaveCount(0);
    await row.getByRole("button", { name: "去审核" }).click();
  };
  const tool = () => page.getByRole("dialog").getByText("工具说明",{exact:true}).first();
  const preview = () => called("/evolution/tasks/preview").at(-1)?.body;
  const press = async (name: string | RegExp) =>
    btn(name === "导出 Trace" ? /导出 Trace/ : name)
      .first()
      .click();
  const focusPicker = page.getByRole("dialog", {
    name: "选择重点优化用例",
    exact: true,
  });
  const rangePicker = page.getByRole("dialog", {
    name: "选择评测用例",
    exact: true,
  });
  const pickerCase = (picker: Locator, id: number) =>
    picker.getByRole("checkbox", { name: "用例 #" + id, exact: true });
  const finishPicker = async (picker: Locator, save: boolean) => {
    await picker
      .getByRole("button", {
        name: save ? "确认选择" : "取消",
        exact: true,
      })
      .click();
    await expect(picker).toBeHidden();
  };
  const allCases = page.getByRole("radio", {
    name: "全部用例（推荐）",
    exact: true,
  });
  const someCases = page.getByRole("radio", { name: "部分用例", exact: true });
  const openAdvanced = async () => {
    await expect(someCases).toBeHidden();
    await page.getByText("高级设置", { exact: true }).click();
    await expect(allCases).toBeChecked();
  };
  const focusCount = page.getByText("已选重点用例 1 条", { exact: true });
  const watchCoverage = async (partial: boolean) => {
    const count = partial ? 1 : 2;
    await expect
      .poll(() => preview()?.case_ids)
      .toEqual(partial ? [41] : undefined);
    await expect(btn("启动演进")).toBeEnabled();
    await expect(
      page.getByText("本次评测用例数 " + count, { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByText("基线执行次数 " + count, { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByText("预计最多执行次数 " + 7 * count, { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByText(partial ? "未覆盖用例 1 条" : "未覆盖用例 0 条", {
        exact: true,
      }),
    ).toBeVisible();
    const warning = page.getByText(
      "未覆盖用例不参与本次复评，无法判断这些用例是否退化。",
    );
    if (partial) await expect(warning).toBeVisible();
    else await expect(warning).toBeHidden();
  };
  const expectCoverage = async (partial: boolean, comparing = false) => {
    if (!comparing) {
      await expect(page.getByRole("group", { name: "评测范围", exact: true })).toHaveCount(0);
      await expect(page.getByText("未覆盖 1 条", { exact: true })).toHaveCount(partial ? 1 : 0);
      const result = page.getByRole("table", { name: "优化效果" });
      await expect(result.getByRole("row").filter({ hasText: "通过率" })).toHaveText(
        partial ? "通过率0%100%+100 个百分点" : "通过率50%100%+50 个百分点");
      await expect(result.getByRole("row").filter({ hasText: /^通过题数/ })).toHaveText(
        partial ? "通过题数0/11/1+1" : "通过题数1/22/2+1");
      await expect(page.getByRole("group", { name: "目标初筛" })).toHaveCount(0);
      return;
    }
    const host = page.getByRole("dialog");
    const group = host.getByRole("group", { name: "评测范围", exact: true });
    await expect(group).toContainText(
      partial ? "部分用例（1/2 条）" : "全部用例（2 条）",
    );
    await expect(group).toContainText("重点优化 1 条");
    if (partial) await expect(group).toContainText("未覆盖 1 条");
    else await expect(group).not.toContainText("未覆盖");
    await expect(
      host.getByText(partial ? "0/1 → 1/1" : "1/2 → 2/2", { exact: true }),
    ).toBeVisible();
  };
  const importThenStartFromCenter = async () => {
    await expect(btn("发起离线演进")).toHaveCount(0);
    await box("月报问题 0").check();
    await box("月报问题 1").check();
    await selected(2);
    await press("转为评测用例");
    const review = page.locator(".ant-modal:visible");
    await expect(review).toContainText("审核评测用例");
    await expect(btn("确认导入")).toBeDisabled();
    await select(review.getByRole("combobox", { name: "评测集" }), "币种复核集");
    const answers = ["100 USD、20 CNY", "80 USD、40 CNY"];
    for (const [i, answer] of answers.entries()) {
      await expect(review).toContainText("月报问题 " + i);
      const field = review.getByLabel("参考答案（可选）").nth(i);
      await expect(field).toHaveValue("");
      await field.fill(answer);

    }
    expect(called("/evaluation-sets/trace-preview").at(-1)?.body).toMatchObject({
      evaluation_set_id: 24, sources: [source(0), source(1)],
    });
    await press("确认导入");
    await expect(review).toBeHidden();
    await expect(page).toHaveURL(/evaluation.*set=24/);
    expect(called("/evolution/tasks")).toHaveLength(0);
    expect(traceCases()).toMatchObject(answers.map((answer, i) => ({
      source: source(i), inputs: { query: "月报问题 " + i },
      label: { answer }, review: "human_verified",
    })));
    await navigate("/evolution");
    await press("新建演进任务");
    const form = page.getByRole("dialog", { name: "新建演进任务" });
    const pick = (name: string, text: string) => select(form.getByRole("combobox", { name, exact: true }), text);
    await pick("智能体", "财务助手");
    await pick("智能体版本", "v7");
    await pick("评测集", "币种复核集");
    await press("选择用例");
    for (const id of [51,52]) await pickerCase(focusPicker,id).check();
    await finishPicker(focusPicker,true);
    await expect(form).toContainText("币种复核集");
    await expect(form).toContainText("财务助手");
    await expect(form).toContainText("v7");
    await expect(form).toContainText("已选重点用例 2 条");
    await form.getByLabel("任务名称").fill("从轨迹复核币种");
    await expect(btn("启动演进")).toBeDisabled();
    expect(called("/evolution/tasks")).toHaveLength(0);
    const evaluator = form.getByRole("combobox", { name: "评估器", exact: true });
    await select(evaluator, "金额核对");
    await evaluator.press("Escape");
    await form.getByText("自定义范围", { exact: true }).click();
    await expect(btn("启动演进")).toBeDisabled();
    await box("业务 Prompt").check();
    await expect(btn("启动演进")).toBeEnabled();
    await expect(form).toContainText("本次评测用例数 3");
    const options = {
      title: "从轨迹复核币种", evaluation_set_id: 24, agent_id: 12,
      agent_version_no: 7, focus_case_ids: [51, 52], primary_evaluator_id: 11,
      scope_mode: "custom", components: ["prompt"],
    };
    expect(preview()).toMatchObject(options);
    expect(preview()).not.toHaveProperty("case_ids");
    expect(called("/evolution/tasks")).toHaveLength(0);
    await press("启动演进");
    await expect(page).toHaveURL(/evolution\/84/);
    await expect(page.getByRole("heading", { name: options.title })).toBeVisible();
    const [created] = called("/evolution/tasks");
    expect(created.body).toMatchObject({ ...options, config_digest: expect.any(String) });
    expect(created.body).not.toHaveProperty("case_ids");
    expect(created.body).not.toHaveProperty("source_evaluation_id");
    expect(called("/evolution/tasks")).toHaveLength(1);
  };
  const assertions: string[] = [];
  contract.deferCleanup(async () => {
    // Stop polling before removing the request handlers.
    if (!page.isClosed()) await page.goto("about:blank");
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await page.context().clearCookies();
    approved.clear();
    released.clear();
    started.clear();
  });

  await executeFixedScenario(ctx, {
    preconditions: [
      async () => {
        await page.setViewportSize({ width: 1440, height: 1024 });
        await prepareWorkbench(page, 1, { histories: [history] });
        await setup();
        await navigate(`/workbench?conversation_id=${history.conversation_id}`);
        await expect(page.getByText("月报答案 1").first()).toBeVisible();
        await press("加载更早的消息");
        await expect(page.getByText("月报答案 0").first()).toBeVisible();
      },
      async () => {
        expect(approved.size + released.size).toBe(0);
        expect(called("/evolution/tasks")).toHaveLength(0);
      },
    ],
    steps: [
      async () => {
        await btn("点踩").first().click();
        await press("跳过");
        await page.reload();
        await press("加载更早的消息");
        await expect(btn("点踩").first()).toHaveAttribute(
          "aria-pressed",
          "true",
        );
        await press("编辑评价");
        await page
          .getByPlaceholder("说明哪里需要改进（可选）")
          .fill("按币种分别汇总");
        await press("保存修改");
        await expect(
          page.getByText("按币种分别汇总", { exact: true }),
        ).toBeVisible();
        await expect(btn("点踩").last()).toHaveAttribute(
          "aria-pressed",
          "false",
        );
        await btn("点踩").first().click();
        await expect(btn("点踩").first()).toHaveAttribute("aria-pressed", "false");
        await expect(page.getByText("按币种分别汇总", { exact: true })).toHaveCount(0);
        const more = page.locator(".aui-assistant-action-bar-root").first().getByRole("button", { name: "更多" });
        await more.click();
        await expect(page.getByRole("menuitem", { name: "诊断归因" })).toBeVisible();
        await expect(page.getByRole("menuitem", { name: "查看回复轨迹" })).toBeVisible();
        await page.getByRole("menuitem", { name: "转为评测用例" }).click();
        await expect.poll(() => called("/evaluation-sets/trace-preview").at(-1)?.body.sources)
          .toEqual([{ ...source(0), feedback_revision: 3 }]);
        expect(called("/evaluation-sets/trace-import")).toHaveLength(0);
        await page.keyboard.press("Escape");
        assertions.push("feedback");
      },
      async () => {
        await page.unrouteAll({ behavior: "ignoreErrors" });
        await installTrajectoryFixture(page, (req, status) =>
          contract.expectMock5xx(req, status),
        );
        await setup();
        await navigate("/observability");
        await press("更多筛选");
        const version = page.getByRole("combobox", { name: "执行版本" }),
          agent = page.getByRole("combobox", { name: "智能体" });
        await expect(version).toBeDisabled();
        await select(agent, "财务助手");
        await select(version, "V7");
        await box("选中本页回复").check();
        await select(agent, "备用助手");
        await selected(0);
        await expect(box("选中本页回复")).toBeDisabled();
        await select(agent, "财务助手");
        await select(version, "V8");
        await select(page.getByRole("combobox", { name: "评价" }), "踩");
        await expect(box("选中本页回复")).toBeDisabled();
        await select(version, "V7");
        await select(page.getByRole("combobox", { name: "评论" }), "有评论");
        // One matching reply stays in range. Older and newer replies must drop out.
        const start = page.getByLabel("回复开始时间", { exact: true });
        const end = page.getByLabel("回复结束时间", { exact: true });
        const timeQuery = (from: boolean, to: boolean) =>
          page.waitForRequest((request) => {
            const url = new URL(request.url());
            return (
              url.pathname.endsWith("/trajectory/records") &&
              url.searchParams.has("reply_started_from") === from &&
              url.searchParams.has("reply_started_to") === to
            );
          });
        const onlyStart = timeQuery(true, false);
        await start.fill("2026-11-08 00:00:00");
        await start.press("Enter");
        expect(
          new URL((await onlyStart).url()).searchParams.get(
            "reply_started_from",
          ),
        ).toBe(new Date("2026-11-08T00:00:00").toISOString());
        await expect(end).toHaveValue("");
        const filtered = timeQuery(true, true);
        await end.fill("2026-11-12 23:59:59");
        await end.press("Enter");
        const query = new URL((await filtered).url()).searchParams;
        expect(Object.fromEntries(query)).toMatchObject({
          agent_id: "12",
          agent_version_no: "7",
          opinion: "N",
          has_comment: "true",
          reply_started_from: new Date("2026-11-08T00:00:00").toISOString(),
          reply_started_to: new Date("2026-11-12T23:59:59").toISOString(),
        });
        await expect(btn("匹配 1 条")).toHaveCount(1);
        await press("匹配 1 条");
        await expect(box("月报问题 1")).toHaveCount(0);
        await box("第 2 次执行").check();
        const segment = await download(async () => {
          await press("导出 Trace");
          await confirm();
        });
        expect(segment).toEqual([{
          source: { conversation_id: history.conversation_id, trajectory_id: "segment-2" },
          trajectory_id: "segment-2", turn_no: 2, agent_id: "12", agent_version_no: 7,
          status: "success", started_at: "2026-11-10T01:00:00Z",
        }]);
        await box("第 2 次执行").uncheck();
        await page.getByRole("button", { name: /月报问题 0/ }).click();
        const header = page.locator(".ant-drawer-header:visible");
        const ready = page.waitForEvent("download");
        await header.getByRole("button", { name: "导出", exact: true }).click();
        const zip = await ready;
        try {
          expect(archiveRequests).toHaveLength(1);
          expect(Object.fromEntries(archiveRequests[0].searchParams)).toEqual({
            tenant_id: "tenant",
            target_user_id: "owner",
          });
          expect(
            fullRow.matched_replies.map((r) => r.source.assistant_message_id),
          ).toEqual([101, 103, 105]);
          expect(zip.suggestedFilename()).toBe(
            `trajectory-${history.conversation_id}.zip`,
          );
          expect((await buffer(await zip.createReadStream())).equals(completeZip)).toBe(
            true,
          );
        } finally {
          await zip.delete();
        }
        await header.getByRole("button", { name: "关闭", exact: true }).click();
        await expect(header).toHaveCount(0);
        const clearBound = async (input: Locator) => {
          const bound = input === start ? "回复开始时间" : "回复结束时间";
          await page.locator(".trajectory-active-filters .ant-tag").filter({ hasText: bound })
            .locator(".ant-tag-close-icon").click();
        };
        const onlyEnd = timeQuery(false, true);
        await clearBound(start);
        await expect(start).toHaveValue("");
        await expect(end).toHaveValue("2026-11-12 23:59:59");
        expect(
          new URL((await onlyEnd).url()).searchParams.get("reply_started_to"),
        ).toBe(new Date("2026-11-12T23:59:59").toISOString());
        await clearBound(end);
        await expect(end).toHaveValue("");
        const search = page.getByRole("combobox", { name: "搜索会话名称或 ID" });
        await search.fill("月报");
        await search.press("Enter");
        await expect.poll(() => recordQueries.at(-1)?.get("conversation_query")).toBe("月报");
        const queryStart = recordQueries.length;
        await press("匹配 2 条");
        await expect(box("月报问题 0")).toBeVisible();
        await box("月报问题 0").check();
        await selected(1);
        await expect(box("选中本会话回复").first()).toHaveJSProperty(
          "indeterminate",
          true,
        );
        await box("选中本会话回复").first().check();
        await selected(2);
        await page.locator(".ant-pagination-item-2").first().click();
        await box("选中本页回复").check();
        await selected(3);
        const exported = await download(async () => {
          await press("导出 Trace");
          await confirm();
        });
        expect(exported).toHaveLength(3);
        expect(
          exported.every(
            (row: any) =>
              row.agent_version_no === 7 && row.opinion_flag === "N",
          ),
        ).toBeTruthy();
        await press("全选筛选结果");
        await selected(12);
        await press("清空选择");
        await selected(0);
        const all = await download(async () => {
          await press("导出 Trace");
          await confirm();
        });
        expect(all).toHaveLength(12);
        const collected = recordQueries.slice(queryStart);
        expect(collected.some((q) => q.get("page") === "2")).toBe(true);
        expect(collected.filter((q) => q.get("page_size") === "20").length).toBeGreaterThanOrEqual(3);
        for (const q of collected)
          expect(Object.fromEntries(q)).toMatchObject({
            conversation_query: "月报",
            agent_version_no: "7",
            opinion: "N",
            has_comment: "true",
          });
        await page.locator(".ant-pagination-item-1").first().click();
        await box("选中本会话回复").first().check();
        await selected(2);
        await press("转为评测用例");
        await expect(box("已核对，纳入本次导入")).toHaveCount(0);
        await expect(page.getByLabel("参考答案（可选）").first()).toHaveValue("");
        await press("采用原回答");
        await expect(page.getByLabel("参考答案（可选）").first()).toHaveValue("120 CNY");
        await page.getByLabel("参考答案（可选）").nth(1).fill("100 USD、20 CNY");
        await press("移除用例");
        const one = await download(() => press("下载用例 JSON"));
        expect(one[0]).not.toHaveProperty("review");
        expect(one.map((row: any) => row.turn_order)).toEqual([1]);
        await select(page.getByRole("combobox", { name: "评测集" }), "月报集");
        await expect(page.getByText("该评测集已包含此来源")).toBeVisible();
        await expect(page.getByLabel("参考答案（可选）")).toHaveValue(
          "100 USD、20 CNY",
        );
        await page.getByLabel("参考答案（可选）").fill("100 USD、20 CNY");
        expect(called("/evaluation-sets/trace-import").length).toBe(0);
        const drafts = await download(() => press("下载用例 JSON"));
        expect(drafts).toHaveLength(1);
        expect(called("/evaluation-sets/trace-import")).toHaveLength(0);
        await press("确认导入");
        await expect(page).toHaveURL(/evaluation.*set=23/);
        expect(
          called("/evaluation-sets/trace-import")[0].body.cases[0].turn_order,
        ).toBe(2);
        assertions.push("replies");
      },
      async () => {
        await expect(btn("发起自演进")).toHaveCount(0);
        await navigate("/evolution");
        await press("新建演进任务");
        await select(page.getByRole("combobox", { name: "评测集", exact: true }), "月报集");
        await expect(page.getByText("智能选择")).toBeVisible();
        await expect(btn("启动演进")).toBeDisabled();
        await expect(
          page.getByText("重点优化用例（可选）", { exact: true }),
        ).toBeVisible();
        await press("选择用例");
        const search = focusPicker.getByRole("textbox", { name: "搜索用例" });
        await expect(pickerCase(focusPicker, 42)).not.toBeChecked();
        await search.fill("正常月报");
        await expect(pickerCase(focusPicker, 41)).toHaveCount(0);
        await pickerCase(focusPicker, 42).check();
        await search.clear();
        await expect(pickerCase(focusPicker, 42)).toBeChecked();
        await finishPicker(focusPicker, true);
        await expect(focusCount).toBeVisible();
        await press("清空重点用例");
        await expect(focusCount).toBeHidden();
        await expect(btn("启动演进")).toBeDisabled();
        await press("取消");
        await navigate("/evaluation?tab=sets");
        await press("从 Trace 导入");
        await expect(page).toHaveURL(/observability.*replies=1/);
        await expect(box("月报问题 0")).toBeVisible();
        await importThenStartFromCenter();
        await navigate("/evaluation/18");
        await page
          .locator("tr.ant-table-row")
          .filter({ hasText: "月报错题" })
          .getByRole("checkbox",{name:"选择行"})
          .check();
        await press("发起自演进");
        await page.getByLabel("任务名称").fill("月报优先诊断");
        await expect(focusCount).toBeVisible();
        await watchCoverage(false);
        expect(preview().focus_case_ids).toEqual([41]);
        expect(preview().case_ids).toBeUndefined();
        await press("选择用例");
        await expect(pickerCase(focusPicker, 41)).toBeChecked();
        await expect(pickerCase(focusPicker, 42)).not.toBeChecked();
        await pickerCase(focusPicker, 41).uncheck();
        await finishPicker(focusPicker, false);
        await expect(focusCount).toBeVisible();
        await openAdvanced();
        await someCases.check();
        await watchCoverage(true);
        await press("选择评测用例");
        await expect(pickerCase(rangePicker, 41)).toBeChecked();
        await expect(pickerCase(rangePicker, 41)).toBeDisabled();
        await pickerCase(rangePicker, 42).check();
        await finishPicker(rangePicker, false);
        await watchCoverage(true);
        await allCases.check();
        await watchCoverage(false);
        expect(preview().focus_case_ids).toEqual([41]);
        await press("启动演进");
        await expect(page).toHaveURL(/evolution\/81/);
        await page.reload();
        await expect(page.getByText("月报优先诊断").first()).toBeVisible();
        await expectCoverage(false);
        expect(called("/evolution/tasks")).toHaveLength(2);
        expect(called("/evolution/tasks")[1].body.case_ids).toBeUndefined();

        await navigate("/evaluation/18");
        await press("发起自演进");
        await page.getByLabel("任务名称").fill("月报部分评测");
        await watchCoverage(false);
        await openAdvanced();
        await someCases.check();
        await expect(btn("启动演进")).toBeDisabled();
        await expect(
          page.getByText(
            "已选择部分用例，请在高级设置中至少选择一条评测用例。",
          ),
        ).toBeVisible();
        await press("选择评测用例");
        await pickerCase(rangePicker, 41).check();
        await finishPicker(rangePicker, true);
        await watchCoverage(true);
        await press("选择用例");
        await pickerCase(focusPicker, 41).check();
        await finishPicker(focusPicker, true);
        await expect.poll(() => preview()?.focus_case_ids).toEqual([41]);
        await watchCoverage(true);
        await press("启动演进");
        await expect(page).toHaveURL(/evolution\/83/);
        await page.reload();
        await expectCoverage(true);
        await press("去审核");
        await expectCoverage(true, true);
        await press("关闭");
        await expect(page.getByRole("dialog")).toBeHidden();
        await expectCoverage(true);
        assertions.push("report");
      },
      async () => {
        await navigate("/evolution");
        for (const label of ["在线演进", "离线演进", "全部任务"])
          await page.getByRole("tab", { name: label }).click();
        await page
          .getByText(/仅看待处理/)
          .first()
          .click();
        await open("月报优先诊断");
        await expectCoverage(false, true);
        await expect(btn("晋升 C2")).toBeVisible();
        await press("关闭");
        await expect(page).toHaveURL(/pending_only=true/);
        await page.getByRole("link", { name: "月报优先诊断" }).click();
        await expect(page.getByText(/错误地合并了多币种金额/)).toBeVisible();
        await expect(page.getByText(/先核对币种|修改已授权对象|应用到哪里/)).toHaveCount(0);
        const change = page.getByRole("button", {name:/工具说明.*查询流水/});
        const chat = page.getByRole("link", { name: "去对话" });
        await expect(chat).toHaveCount(0);
        await expect(btn(/试用候选版本|^试跑$/)).toHaveCount(0);
        await expect(page.getByRole("columnheader", { name: "优化前" })).not.toHaveCSS("padding-left", "0px");
        await expect(page.getByText(/离线演进 ·/)).toHaveCount(0);
        await expect(change).toHaveAttribute("aria-expanded","true");
        await expect(page.getByText("按分返回金额",{exact:true})).toBeVisible();
        await change.click();
        await expect(change).toHaveAttribute("aria-expanded","false");
        await expect(page.getByText("按分返回金额",{exact:true})).toBeHidden();
        await press("去审核");
        await expect(tool()).toBeVisible();
        await expect(btn(/试用候选版本|^试跑$/)).toHaveCount(0);
        await expect(btn("晋升 C2")).toBeVisible();
        await expect(btn(/^C[1-3]|查看修订/)).toHaveCount(0);
        await expect(page.getByRole("dialog").getByText("业务 Prompt",{exact:true})).toBeVisible();
        await press("关闭");
        await expect(page).toHaveURL(/evolution\/81/);
        const reportLink = page
          .getByRole("link", { name: /查看评测报告 #912/ })
          .first();
        await expect(reportLink).toHaveAttribute("href", /evaluation\/912/);
        await reportLink.click();
        await expect(page).toHaveURL(/evaluation\/912/);
        await expect(
          page.getByText("演进对照", { exact: true }).first(),
        ).toBeVisible();
        await expect(
          page
            .getByRole("row")
            .filter({ hasText: "月报错题" })
            .getByText("改善", { exact: true }),
        ).toBeVisible();
        await expect(
          page
            .getByRole("row")
            .filter({ hasText: "正常月报" })
            .getByText("无变化", { exact: true }),
        ).toBeVisible();
        readOnly = true;
        await navigate("/evolution/81");
        await press("优化产物");
        await expect(tool()).toBeVisible();
        await checkOnly();
        readOnly = false;
        assertions.push("read");
      },
      async () => {
        await navigate("/evolution/81");
        await press("去审核");
        await expect(btn("晋升 C1")).toHaveCount(0);
        await press("晋升 C2");
        await press("返回产物");
        expect(approved.size).toBe(0);
        await press("晋升 C2");
        await confirm();
        await expect(btn("发布新版")).toBeVisible();
        expect(released.size).toBe(0);
        await page.reload();
        await press("去发布");
        await expect(page.getByRole("link", { name: "去对话", includeHidden: true })).toHaveCount(0);
        await expect(btn("发布新版")).toBeVisible();
        await expect(btn(/^C[1-3]/)).toHaveCount(0);
        await press("发布新版");
        await confirm();
        await expect.poll(() => released.get(81)).toBe(8);
        await checkOnly();
        await press("关闭");
        const liveChat = page.getByRole("link", { name: "去对话" });
        await expect(liveChat).toHaveAttribute("href", /newchat\?agent_id=12$/);
        await expect(liveChat).toBeVisible();
        await expect(liveChat).not.toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
        await expect(page.getByText("当前线上版本", { exact: true })).toBeVisible();
        await page.getByRole("link", { name: "查看线上执行" }).click();
        await expect(page).toHaveURL(/agent_id=12.*agent_version_no=8/);
        assertions.push("release");
      },
      async () => {
        await navigate("/evaluation/18");
        await press("发起自演进");
        await page.getByLabel("任务名称").fill("退款工具");
        await expect(btn("启动演进")).toBeEnabled();
        expect(preview().scope_mode).toBe("auto");
        expect(preview().components).toBeUndefined();
        expect(preview()).not.toHaveProperty("allow_tool_config");
        expect(preview()).not.toHaveProperty("allow_skill_script");
        await expect(box("允许调整工具预设参数值")).toHaveCount(0);
        await expect(box("允许修改已有技能脚本")).toHaveCount(0);
        await page.getByText("自定义范围", { exact: true }).click();
        await expect(box("工具预设参数值")).not.toBeChecked();
        for(const group of ["提示词","技能","工具"]) await expect(box(group)).toHaveCount(0);
        await expect(btn("启动演进")).toBeDisabled();
        await box("技能正文").check();
        await expect
          .poll(() => preview().components)
          .toEqual(["skill_content"]);
        await box("技能正文").uncheck();
        await box("业务 Prompt").check();
        await expect.poll(() => preview().components).toEqual(["prompt"]);
        await box("业务 Prompt").uncheck();
        await box("工具说明").check();
        await expect(box("工具参数说明")).not.toBeChecked();
        await box("工具参数说明").check();
        await expect
          .poll(() => preview().components)
          .toEqual(["tool_description", "tool_parameter_description"]);
        await box("工具说明").uncheck();
        await box("工具参数说明").uncheck();
        for (const [label, key] of [
          ["技能摘要", "skill_description"],
          ["技能脚本", "skill_script"],
          ["工具说明", "tool_description"],
          ["工具参数说明", "tool_parameter_description"],
          ["工具预设参数值", "tool_config"],
        ]) {
          await box(label).check();
          await expect.poll(() => preview().components).toEqual([key]);
          await box(label).uncheck();
        }
        assertions.push("scope");
      },
      async () => {
        await navigate("/evolution");
        await open("退款去重");
        await expect(btn("晋升 C4")).toBeVisible();
        const drawer = page.getByRole("dialog");
        await expect(drawer.getByRole("combobox",{name:"对照版本"})).toHaveCount(0);
        await expect(drawer.getByRole("link",{name:"查看评测报告 #924"})).toBeVisible();
        await expect(drawer.getByRole("link",{name:"查看评测报告 #921"})).toHaveCount(0);
        await expect(drawer).toContainText("按分返回金额");
        await expect(drawer).toContainText("按退款编号去重");
        await expect(drawer).not.toContainText("尝试记录");
        await expect(drawer).not.toContainText("trajectory_id");
        await expect(drawer).not.toContainText("重复换算");
        await expect(tool()).toBeVisible();
        await expect(drawer.getByText("技能正文",{exact:true})).toBeVisible();
        await press("晋升 C4");
        await confirm();
        await press("发布新版");
        await confirm();
        await expect.poll(() => released.get(82)).toBe(9);
        await page.reload();
        await page.getByRole("link",{name:"退款去重"}).click();
        await press("优化产物");
        await expect(page.getByRole("dialog").getByText("技能正文",{exact:true})).toBeVisible();
        await checkOnly();
        assertions.push("lineage");
      },
    ],
    assertions: [
      async () => {
        expect(
          called("/conversation/message/update_opinion").map(
            (x) => x.body.message_id,
          ),
        ).toEqual([101, 101, 101]);
        expect(called("/conversation/message/update_opinion").map(
          ({body}) => [body.reply_revision, body.feedback_revision, body.opinion, body.comment],
        )).toEqual([[1, 0, "N", undefined], [1, 1, "N", "按币种分别汇总"], [1, 2, null, undefined]]);
        expect(feedback.comment).toBeNull();
      },
      async () => {
        expect(
          called("/evaluation-sets/trace-import")[0].body.cases,
        ).toHaveLength(1);
        expect(called("/evaluation-sets/trace-import")).toHaveLength(2);
        expect(called("/evolution/tasks/from-trace")).toHaveLength(0);
      },
      async () => {
        expect(called("/evolution/tasks")).toHaveLength(3);
        expect(called("/evolution/tasks")[1].body).toMatchObject({
          title: "月报优先诊断",
          agent_id: 12,
          agent_version_no: 7,
          source_evaluation_id: 18,
          focus_case_ids: [41],
        });
        expect(called("/evolution/tasks")[1].body.case_ids).toBeUndefined();
        expect(called("/evolution/tasks")[2].body).toMatchObject({
          title: "月报部分评测",
          agent_id: 12,
          agent_version_no: 7,
          source_evaluation_id: 18,
          focus_case_ids: [41],
          case_ids: [41],
        });
      },
      async () => {
        expect(assertions).toContain("read");
        expect(called("/agent-evaluations")).toHaveLength(0);
      },
      async () => {
        expect(assertions).toContain("scope");
        expect(
          called("/evolution/tasks/preview").every((x) => !x.body.core),
        ).toBeTruthy();
      },
      async () => {
        expect(approved.get(82)).toBe(824);
        expect(called("/evolution/candidates/824/publish")).toHaveLength(1);
        expect(called("/agent/update")).toHaveLength(0);
      },
      async () => {
        expect(approved.get(81)).toBe(812);
        expect(called("/evolution/candidates/811/publish")).toHaveLength(0);
        expect(called("/evolution/candidates/812/publish")).toHaveLength(1);
      },
    ],
  });
});
