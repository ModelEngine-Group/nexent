// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, type Route } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";
import { installTrajectoryFixture } from "../../infra/automation/d4/fixtures/trajectory";
import {
  prepareWorkbench,
  mockAgentChatDiscovery,
} from "../../infra/automation/d4/fixtures/workbench-controls";

const BASE = process.env.NEXENT_BASE_URL || "http://localhost:3000";
const history = {
  conversation_id: 42,
  conversation_title: "Currency audit",
  agent_id: 1,
  create_time: Date.now(),
  update_time: Date.now(),
  last_activity_time: Date.now(),
  pinned_at: null,
};
const agentHistory = {
  ...history,
  conversation_id: 41,
  conversation_title: "Friday audit",
  agent_id: 12,
  conversation_type: "agent_chat",
};
const original = "Subtract every refund.";
const revised =
  original + "\n\n## Nexent Experience\nDeduplicate by refund ID.";
const labels = ["正例", "变化输入", "反例", "正常对照"];
const prompts = ["March subtotal", "April subtotal", "Weather", "Balance"];
const reply = (id: number) => ({
  conversation_id: 42,
  assistant_message_id: id,
  reply_revision: 1,
  feedback_revision: id === 101 ? 1 : 0,
});
const owner = {
  user_id: "administrator",
  user_email: "fixture@example.test",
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
    "/resource-space",
    "/evaluation",
    "/evolution",
    "/observability",
  ],
};

journey("AGENT-EVOLUTION-D4-002", async ({ page, contract }) => {
  const calls: { path: string; body: any }[] = [];
  const tasks = new Map<number, any>(),
    candidates = new Map<number, any>();
  const bindings = { agent: 8, workbench: 9, other: 8 };
  const library = new Set<number>([8, 9]);
  // Keep the first confirmation in flight until both pages submit.
  const draftSources = new Set<typeof page>();
  const draftReaders = new Set<typeof page>();
  let releaseDraft!: () => void;
  const draftGate = new Promise<void>((resolve) => {
    releaseDraft = resolve;
  });
  let epoch = 0,
    enabled = false,
    feedback = false;
  const writes = (suffix: string) =>
    calls.filter((x) => x.path.endsWith(suffix));
  function suggestion(
    mid: number,
    trigger: "manual" | "auto",
    title: string,
    kind = "new_skill",
  ) {
    const t = {
      task_id: mid,
      title,
      kind: "online",
      trigger,
      agent_id: 12,
      agent_name: "Friday",
      agent_version_no: 3,
      base_version: 3,
      status: "WAITING_CONFIRMATION",
      display_status: "waiting_confirmation",
      max_rounds: 1,
      consumed_runs: 0,
      source_summary: { ...reply(mid), workbench_version: 3 },
      created_at: new Date().toISOString(),
      suggestion: {
        title,
        summary:
          kind === "new_skill"
            ? "Reconcile the monthly ledger"
            : "Read refund B at step 2",
        kind,
      },
      actions: ["draft", "dismiss"],
      candidate_count: 0,
      attempts: [],
      candidate_actions: [],
    };
    tasks.set(mid, t);
    return t;
  }
  function candidate(task: any, value?: any) {
    const id = task.task_id * 10 + task.attempts.length + 1;
    const delta =
      task.suggestion.kind === "new_skill"
        ? {
            component: "new_skill",
            field_path: "SKILL.md",
            before: null,
            after: value || {
              name: "report-skill",
              description: "Reconcile ledger",
              content: "Read ledger and subtotal per currency.",
            },
          }
        : {
            component: "skill_content",
            binding_id: 9,
            skill_id: 9,
            name: "refund",
            field_path: "content",
            before: original,
            after: revised,
          };
    const c = {
      candidate_id: id,
      task_id: task.task_id,
      attempt_id: id,
      parent_id: task.attempts.at(-1)?.candidate_id ?? null,
      content_digest: "digest-" + id,
      status: "DRAFT",
      delta,
      cumulative_diff: [delta],
      actions: ["revise", "validate", "reject"],
    };
    candidates.set(id, c);
    const a = {
      attempt_id: id,
      attempt_no: task.attempts.length,
      phase: "GENERATING",
      candidate_id: id,
      component: delta.component,
      candidate_status: "DRAFT",
      rationale: task.suggestion.summary,
      evidence: [{ name: "ReadSkillMdTool", skill_id: 9 }],
    };
    task.attempts.push(a);
    Object.assign(task, {
      status: "COMPLETED",
      display_status: "draft",
      display_candidate_id: id,
      candidate_count: task.attempts.length,
      candidate_status: "DRAFT",
      actions: [],
      candidate_actions: c.actions,
      selected_candidate_id: task.selected_candidate_id ?? null,
      approved_candidate_id: null,
    });
    return c;
  }
  const publish = (mid: number, admission: number) => {
    if (admission !== epoch || !enabled || tasks.has(mid)) return;
    candidate(suggestion(mid, "auto", "Refund audit B", "skill_content"));
  };
  const handle = async (route: Route) => {
    const req = route.request(),
      url = new URL(req.url()),
      path = url.pathname.replace(/^.*\/api\//, "/");
    const body = req.postData() ? req.postDataJSON() : {};
    if (req.method() !== "GET") calls.push({ path, body });
    const send = (json: any, status = 200) => route.fulfill({ json, status });
    const ok = (data: any) => send({ code: 0, data });
    if (path === "/config/load_config")
      return send({
        config: {
          models: {
            llm: {
              id: 1,
              modelName: "Fixture Model",
              displayName: "Fixture Model",
              apiConfig: {},
            },
          },
        },
      });
    if (path === "/tenant_config/deployment_version")
      return send({
        deployment_version: "full",
        app_version: "test",
        status: "success",
        enable_agent_workbench: true,
      });
    if (path === "/user/current_user_info") return ok({ user: owner });
    if (/^\/conversation\/(41|42)\/model_preferences$/.test(path))
      return ok({ selected_model_id: 1, model_parameter_preferences: {} });
    if (path === "/conversation/agent_groups")
      return ok({
        items: [
          {
            group_key: "agent:12",
            agent_id: 12,
            agent_name: "Friday",
            agent_available: true,
            last_activity_time: history.last_activity_time,
            matched_conversation: false,
          },
        ],
        pinned_items: [],
        included_items: [],
        next_cursor: null,
      });
    if (
      decodeURIComponent(path) ===
      "/conversation/agent_groups/agent:12/conversations"
    )
      return ok({ items: [agentHistory], pinned_items: [], next_cursor: null });
    if (path === "/conversation/41" || path === "/conversation/42") {
      const ordinary = path === "/conversation/41";
      const ids = ordinary ? [119] : [101, 103, 105, 107, 109, 113];
      const message = ids.flatMap((id, index) => [
        {
          role: "user",
          message_id: id - 1,
          message_index: index * 2,
          message: "Input " + id,
        },
        {
          role: "assistant",
          message_id: id,
          message_index: index * 2 + 1,
          status: "completed",
          source_run_id: String(id).padStart(32, "0"),
          opinion_flag: feedback && id === 101 ? "N" : null,
          reply_revision: 1,
          feedback_revision: feedback && id === 101 ? 1 : 0,
          message: [{ type: "final_answer", content: "Answer " + id }],
        },
      ]);
      if (ordinary)
        return ok([
          { ...agentHistory, message, online_evolution_enabled: false },
        ]);
      return ok([
        {
          ...history,
          chat_mode: "execution",
          workbench_config: {
            schema_version: 4,
            mode: "generic_chat",
            agent_mounts: [],
            skill_mounts: [{ skill_id: bindings.workbench, config_values: {} }],
          },
          runtime_metadata: {},
          runtime_metadata_version: 1,
          message,
          online_evolution_enabled: enabled,
          online_evolution_epoch: epoch,
          workbench_config_version: bindings.workbench === 9 ? 3 : 4,
        },
      ]);
    }
    if (path === "/conversation/message/update_opinion") {
      feedback = body.opinion === "N";
      return ok(true);
    }
    if (path === "/conversations/42/online-evolution") {
      expect(body.expected_epoch).toBe(epoch);
      enabled = body.enabled;
      return send({ conversation_id: 42, enabled, epoch: ++epoch });
    }
    if (path === "/evaluation-sets/trace-preview")
      return send({
        drafts: [
          {
            source: body.sources[0],
            inputs: { query: "Subtotal" },
            answer: "Combined 320",
            label: { answer: "" },
          },
        ],
        missing: [],
      });
    if (path === "/evaluation-sets/trace-import")
      return send({
        evaluation_set_id: 7,
        added_case_ids: [1],
        skipped_sources: [],
      });
    if (
      path === "/repository/skill/mine" ||
      path === "/repository/skill/mine/counts"
    ) {
      const items = [...candidates.values()]
        .filter(
          (entry) =>
            entry.delta.component === "new_skill" &&
            library.has(entry.release?.skill_id),
        )
        .map(({ release, delta }) => ({
          skill_id: release.skill_id,
          name: delta.after.name,
          description: delta.after.description,
          created_by: owner.user_id,
          permission: "EDIT",
          repository_info: [],
          tags: [],
        }));
      const total = items.length;
      const counts = { all: total, created: total, others: 0 };
      return path.endsWith("/counts")
        ? send({ counts })
        : send({
            items,
            counts,
            pagination: { page: 1, page_size: 20, total, total_pages: 1 },
          });
    }
    if (path === "/agent/published_list")
      return send([{ agent_id: 12, name: "Friday" }]);
    if (path === "/evaluation-sets")
      return ok([{ name: "Monthly", evaluation_set_id: 7, case_count: 4 }]);
    if (path === "/evaluators")
      return ok([
        { name: "Currency matching", evaluator_id: 8, status: "PUBLISHED" },
      ]);
    if (path === "/evaluation-sets/7/cases")
      return send({
        data: prompts.map((query, i) => ({
          evaluation_set_case_id: i + 1,
          inputs: { query },
          label: { answer: "Expected" },
        })),
        total: 4,
      });
    if (/^\/trajectory\/conversations\/\d+$/.test(path)) {
      return ok({
        snapshot_id: "conversation-snapshot",
        conversation_id: "42",
        availability: "available",
        coverage: { complete: true },
        active_execution_count: 0,
        executions: [
          {
            trajectory_id: "execution",
            round_no: 1,
            turn_no: 1,
            root_agent_id: "12",
            root_agent_version_no: 3,
            business_status: "completed",
            availability: "available",
            matches_filters: true,
            source: reply(101),
          },
        ],
        next_cursor: null,
      });
    }
    if (path === "/evolution/online-requests") return send({task_id:992}, 202);
    if (path === "/evolution/tasks/from-trace")
      return send({ code: "160601", details: { reason: "manual_online_retired" } }, 422);
    if (path === "/evolution/tasks") {
      const items = [...tasks.values()];
      return send({
        items,
        total: items.length,
        pending_count: items.length,
        page: 1,
        page_size: 100,
      });
    }
    const match = path.match(
      /^\/evolution\/(tasks|candidates)\/(\d+)(?:\/(\w+))?$/,
    );
    if (!match) return route.fallback();
    const [, kind, raw, action] = match,
      id = Number(raw);
    const c = kind === "candidates" ? candidates.get(id) : undefined;
    const t = tasks.get(c?.task_id ?? id);
    if (!action) {
      if (c?.candidate_id === 1051) draftReaders.add(req.frame().page());
      return send(c || t);
    }
    if (action === "draft") {
      if (id === 105) {
        draftSources.add(req.frame().page());
        await draftGate;
      }
      if (!t.candidate_count) candidate(t);
      return send({ task_id: t.task_id }, 202);
    }
    if (action === "dismiss") {
      Object.assign(t, {
        actions: [],
        display_status: "cancelled",
        status: "CANCELLED",
        stop_reason: "dismissed",
      });
      return send({ status: "CANCELLED", stop_reason: "dismissed" });
    }
    expect(body.content_digest).toBe(c.content_digest);
    if (action === "revisions") return send(candidate(t, body.value));
    if (action === "validate") {
      c.target = body.target;
      c.status = "VALIDATED";
      c.validation = {
        passed: 4,
        total: 4,
        score: 1,
        target_ids: body.target_case_ids,
        evidence: [
          {
            case_id: 1,
            execution_id: "run-11",
            effects: [
              {
                component: c.delta.component,
                field_path: c.delta.field_path,
                binding_id: 9,
                skill_read: true,
                observed: true,
              },
            ],
          },
        ],
        destination: c.target,
      };
      c.actions = ["approve", "revise", "reject"];
      Object.assign(t, {
        selected_candidate_id: id,
        display_status: "pending_review",
        validation_summary: c.validation,
      });
    } else if (action === "approve") {
      c.approved_target = body.target;
      c.status = "APPROVED";
      c.actions = ["publish"];
      Object.assign(t, {
        approved_candidate_id: id,
        display_status: "pending_publish",
      });
    } else if (action === "publish") {
      const skill_id = 1000 + id;
      library.add(skill_id);
      c.actions = [];
      if (t.task_id === 107) {
        c.release = { skill_id, reason: "workbench_changed" };
        t.display_status = "unbound";
      } else {
        bindings.workbench = skill_id;
        c.status = "PUBLISHED";
        c.release = { skill_id, workbench_version: 4 };
        t.display_status = "mounted";
      }
      t.release = c.release;
    } else throw new Error("Unexpected mutation " + action);
    t.candidate_status = c.status;
    t.attempts.at(-1).candidate_status = c.status;
    t.candidate_actions = c.actions;
    return send(c, action === "validate" ? 202 : 200);
  };
  const goto = (path: string) => page.goto(BASE + "/zh" + path);
  const button = (name: string | RegExp, scope: any = page) =>
    scope
      .getByRole("button", { name, exact: typeof name === "string" })
      .first();
  const dialog = () => page.locator(".ant-modal:visible").last();
  const confirm = () => dialog().locator(".ant-btn-primary").last().click();
  const chat = async (view = page, ordinary = false) => {
    await prepareWorkbench(view, 1, { histories: [history] });
    await mockAgentChatDiscovery(view, [
      {
        id: "12",
        agent_id: 12,
        name: "Friday",
        display_name: "Friday",
        description: "Analyst",
        current_version_no: 3,
        is_available: true,
        is_main_agent: true,
        model_ids: [1],
        model_names: ["Fixture Model"],
        allow_chat_metadata: true,
      },
    ]);
    await view.route("**/api/**", handle);
    await view.goto(
      BASE +
        (ordinary
          ? "/zh/newchat?conversation_id=41"
          : "/zh/workbench?conversation_id=42"),
    );
  };
  const firstBar = page.locator(".aui-assistant-action-bar-root").first();
  const checkActions = async () => {
    for (const label of ["复制", "刷新", "点赞", "点踩", "更多"]) {
      await expect(button(label, firstBar)).toBeVisible();
    }
    await expect(button("编辑评价", firstBar)).toBeDisabled();
    await expect(button("转为评测用例", firstBar)).toHaveCount(0);
  };
  const reviewFromMore = async () => {
    await button("更多", firstBar).click();
    const menu = page.getByRole("menu");
    await expect(
      menu.getByRole("menuitem", { name: "导出为 Markdown" }),
    ).toBeVisible();
    await menu
      .getByRole("menuitem", { name: "转为评测用例", exact: true })
      .click();
    await expect(menu).toBeHidden();
    await expect(dialog()).toContainText("审核评测用例");
    await expect(dialog()).toContainText("Combined 320");
  };
  const task = async (mid: number) => {
    await goto("/evolution");
    const row = page.getByRole("row").filter({ hasText: tasks.get(mid).title });
    const detail = row.getByRole("link", { name: tasks.get(mid).title, exact: true });
    await expect(detail).toBeVisible();
    await expect(
      row.getByRole("button", { name: /存为技能草稿|忽略建议/ }),
    ).toHaveCount(0);
    await detail.click();
    await expect(page).toHaveURL(new RegExp("/evolution/" + mid + "(?:[?]|$)"));
    await expect(
      page.getByRole("heading", { name: tasks.get(mid).title }),
    ).toBeVisible();
  };
  const reviewSingleTrace = async () => {
    await goto("/observability");
    await page
      .locator(".trajectory-table-panel")
      .getByRole("button", { name: "Friday", exact: true })
      .click();
    const drawer = page.locator(".ant-drawer:visible").last();
    await expect(button("分析本次执行", drawer)).toHaveCount(0);
    await expect(button("转为评测用例", drawer)).toBeVisible();
    const previous = writes("/trace-preview").length;
    await expect(button("发起离线演进", drawer)).toHaveCount(0);
    await button("转为评测用例", drawer).click();
    await expect(dialog()).toContainText("审核评测用例");
    await expect(dialog()).toContainText("Subtotal");
    await expect(dialog()).toContainText("Combined 320");
    expect(writes("/trace-preview").length).toBeGreaterThan(previous);
    expect(writes("/trace-preview").at(-1)?.body.sources).toEqual([reply(101)]);
    await expect(button("确认导入", dialog())).toBeDisabled();
    await button(/取\s*消/, dialog()).click();
    await expect(dialog()).toBeHidden();
    await expect(page).toHaveURL(/observability/);
    expect(writes("/trace-import")).toHaveLength(1);
    expect(writes("/evolution/tasks")).toHaveLength(0);
    expect(writes("/online-evolution")).toHaveLength(0);
  };
  const select = async (label: string, text: string) => {
    await dialog().getByRole("combobox", { name: label, exact: true }).click();
    await page
      .locator(".ant-select-dropdown:visible .ant-select-item-option")
      .filter({ hasText: text })
      .last()
      .click();
    const active = dialog().getByRole("combobox", { name: label, exact: true });
    if ((await active.getAttribute("aria-expanded")) === "true")
      await active.press("Escape");
    await expect(page.locator(".ant-select-dropdown:visible")).toHaveCount(0);
  };
  const validate = async (isNew: boolean, manual = false) => {
    await button("验证改进").click();
    await expect(button("验证改进", dialog())).toBeDisabled();
    await select("评测集", "Monthly");
    await select("评估器", "Currency matching");
    if (isNew) {
      await expect(dialog().getByText(/默认自动识别/)).toBeVisible();
      await expect(button("验证改进", dialog())).toBeEnabled();
      await expect(dialog().getByRole("combobox", {name: labels[0]})).toHaveCount(0);
    }
    if (manual) {
      await dialog().getByText("高级设置").click();
      await dialog().getByText("手动选择四组用例").click();
      await expect(button("验证改进", dialog())).toBeDisabled();
      for (const [i, label] of labels.entries())
        await select(label, prompts[i]);
    } else if (!isNew) await select("复现问题用例", prompts[0]);
    await button("验证改进", dialog()).click();
    await expect(button(/^晋升/)).toBeVisible();
  };
  const approve = async () => {
    await button(/^晋升/).click();
    await confirm();
    await expect(button("挂载到工作台")).toBeVisible();
  };
  const mount = async () => {
    await button("挂载到工作台").click();
    await confirm();
    await expect(button("挂载到工作台")).toHaveCount(0);
  };
  const openMySkill = async (
    skillId: number,
    name: string,
    scope = page.locator("#root"),
  ) => {
    const [list] = await Promise.all([
      page.waitForResponse((r) =>
        new URL(r.url()).pathname.endsWith("/repository/skill/mine"),
      ),
      scope.getByRole("link", { name: "查看我的技能" }).click(),
    ]);
    await expect(page).toHaveURL(/resource-space.*skill.*mine/);
    for (const tab of ["技能", "我的"]) {
      await expect(
        page.getByRole("tab", { name: tab, exact: true }),
      ).toHaveAttribute("aria-selected", "true");
    }
    const { items } = await list.json();
    expect(items).toContainEqual(
      expect.objectContaining({ skill_id: skillId, name }),
    );
    await expect(page.getByText(name, { exact: true })).toBeVisible();
  };
  const units = contract.expectedIds("steps");
  await contract.precondition(
    contract.expectedIds("preconditions")[0],
    async () => {
      await installTrajectoryFixture(page, (request, status) =>
        contract.expectMock5xx(request, status),
      );
      await page.route("**/api/**", handle);
      await page.setViewportSize({ width: 1500, height: 1050 });
      contract.deferCleanup(async () => {
        await page.unrouteAll({ behavior: "ignoreErrors" });
        await page.context().clearCookies();
        tasks.clear();
        candidates.clear();
        library.clear();
      });
    },
  );
  await contract.precondition(
    contract.expectedIds("preconditions")[1],
    async () => {
      expect(bindings).toEqual({ agent: 8, workbench: 9, other: 8 });
      suggestion(109, "manual", "Dismiss monthly");
    },
  );
  await contract.step(units[0], async () => {
    await chat(page, true);
    await expect(page.getByText("Answer 119", { exact: true })).toBeVisible();
    await expect(page).toHaveURL(/\/zh\/newchat\b/);
    await checkActions();
    await reviewFromMore();
    expect(writes("/trace-preview").at(-1)?.body.sources).toEqual([
      { ...reply(119), conversation_id: 41 },
    ]);
    await button(/取\s*消/, dialog()).click();
    await expect(dialog()).toBeHidden();
    expect(writes("/trace-import")).toHaveLength(0);
    await goto("/workbench?conversation_id=42");
    await expect(page.getByText("Answer 101", { exact: true })).toBeVisible();
    const header = page.locator('[data-slot="conversation-toolbar"]');
    await expect(
      header.getByRole("switch", { name: "在线演进" }),
    ).toBeVisible();
    await expect(page.getByRole("switch", { name: "在线演进" })).toHaveCount(1);
    await checkActions();
    await button("点踩", firstBar).click();
    await expect.poll(() => writes("/update_opinion").length).toBe(1);
    await expect(button("编辑评价", firstBar)).toBeEnabled();
    await reviewFromMore();
    expect(writes("/trace-preview").at(-1)?.body.sources).toEqual([reply(101)]);
    await select("评测集", "Monthly");
    await expect(dialog().getByText("待补充", { exact: true })).toBeVisible();
    await button("确认导入", dialog()).click();
    await expect.poll(() => writes("/trace-import").length).toBe(1);
    expect(writes("/trace-import")[0].body.cases[0].label.answer).toBe("");
    expect(writes("/from-trace")).toHaveLength(0);
    await installTrajectoryFixture(page, (request, status) =>
      contract.expectMock5xx(request, status),
    );
    await page.route("**/api/**", handle);
    await reviewSingleTrace();
    expect(writes("/from-trace")).toHaveLength(0);
    expect(enabled).toBeFalsy();
    await chat();
    const toggle = page.getByRole("switch", { name: "在线演进" });
    await expect(toggle).not.toBeChecked();
    await button("发起演进", firstBar).click();
    await expect(dialog()).toContainText("Answer 101");
    await dialog().getByRole("textbox").fill("按币种分别计算小计");
    await button("确认本次请求", dialog()).click();
    await expect.poll(()=>writes("/online-requests").length).toBe(1);
    expect(writes("/online-requests")[0].body).toMatchObject({source:reply(101),objective:"按币种分别计算小计",action:"suggest",include_script:false});
    await expect(toggle).not.toBeChecked();
    await toggle.click();
    await expect(toggle).toBeChecked();
    publish(103, epoch);
    publish(103, epoch);
    await button("刷新建议").click();
    await expect(page.getByText("Refund audit B").first()).toBeVisible();
  });
  await contract.step(units[1], async () => {
    const toggle = page.getByRole("switch", { name: "在线演进" });
    await toggle.click();
    await expect(toggle).not.toBeChecked();
    await toggle.click();
    await expect(toggle).toBeChecked();
    publish(111, 1);
    expect(tasks.has(111)).toBeFalsy();
    await page.reload();
    await expect(page.getByText("Refund audit B").first()).toBeVisible();
    await task(109);
    await expect(page.getByText(/手动触发（历史）/).first()).toBeVisible();
    await expect(button("忽略建议")).toBeVisible();
    await task(103);
    await expect(page.getByText(/自动触发/).first()).toBeVisible();
    await goto("/evolution");
    await expect(page.getByText("Refund audit B", { exact: true })).toHaveCount(
      1,
    );
  });
  await contract.step(units[2], async () => {
    await task(103);
    await page.getByRole("button",{name:/^(优化产物|去审核|去验证|去发布|去挂载)$/}).click();
    await expect(page.locator(".ant-drawer:visible").last()).toContainText(
      "Deduplicate by refund ID.",
    );
    await expect(button(/^晋升/)).toHaveCount(0);
    await validate(false);
    expect(writes("/validate")[0].body.target_case_ids).toEqual([1]);
    expect(writes("/validate")[0].body.target.skill_id).toBe(9);
    expect(bindings.workbench).toBe(9);
  });
  await contract.step(units[3], async () => {
    await approve();
    expect(bindings.workbench).toBe(9);
    await chat();
    const card = page
      .locator(".ant-card")
      .filter({ hasText: "Refund audit B" })
      .last();
    await button("查看改进", card).click();
    await page.getByText("生效证据", { exact: true }).first().click();
    await expect(
      page.getByText("已读取技能", { exact: true }).first(),
    ).toBeVisible();
    await mount();
    expect(bindings.workbench).toBe(2031);
    await expect(page.locator('span[title="#2031"]')).toBeVisible();
    await expect(page.locator('span[title="#9"]')).toHaveCount(0);
    expect(writes("/validate")).toHaveLength(1);
  });
  await contract.step(units[4], async () => {
    suggestion(105, "auto", "Monthly reporting");
    Object.assign(suggestion(113, "auto", "No change for this reply"), {
      status: "NO_IMPROVEMENT",
      display_status: "no_improvement",
      actions: [],
      suggestion: null,
      stop_reason: "equivalent_skill",
    });
    const before = { ...bindings };
    const conversation = await page.context().newPage();
    try {
      await chat(conversation);
      const card = conversation
        .locator(".ant-card")
        .filter({ hasText: "Monthly reporting" })
        .last();
      await task(105);
      await button("存为技能草稿", card).click();
      const noChange = conversation
        .locator('[data-slot="aui_assistant-message-root"]')
        .filter({ hasText: "Answer 113" });
      await expect(noChange).toBeVisible();
      await expect(noChange.locator(".ant-card")).toHaveCount(0);
      await expect(button("点赞", noChange)).toBeVisible();
      await button("存为技能草稿").click();
      const prompt = conversation.locator(".ant-modal:visible").last();
      await expect(prompt).toContainText("Reconcile the monthly ledger");
      await expect(dialog()).toContainText("Reconcile the monthly ledger");
      await Promise.all([
        prompt.locator(".ant-btn-primary").last().click(),
        confirm(),
      ]);
      await expect.poll(() => draftSources.size).toBe(2);
      expect(writes("/105/draft")).toHaveLength(2);
      releaseDraft();
      await button("查看改进", card).click();
      await page.getByRole("button",{name:/^(优化产物|去审核|去验证|去发布|去挂载)$/}).click();
      for (const view of [conversation, page]) {
        await expect(view.locator(".ant-drawer:visible").last()).toContainText(
          "report-skill",
        );
        expect(draftReaders.has(view)).toBeTruthy();
      }
      expect(tasks.get(105).attempts).toHaveLength(1);
    } finally {
      releaseDraft();
      await conversation.close();
    }
    await button("编辑候选").click();
    await dialog()
      .locator('input[value="report-skill"]')
      .fill("monthly-report");
    await button("保存修改", dialog()).click();
    await expect.poll(() => writes("/revisions").length).toBe(1);
    await page.reload();
    await expect(page.getByText("草稿 · 未验证").first()).toBeVisible();
    expect(writes("/validate")).toHaveLength(1);
    expect(library.size).toBe(3);
    expect(bindings).toEqual(before);
    expect(writes("/publish")).toHaveLength(1);
    expect(writes("/revisions")[0].body).not.toHaveProperty("target");
  });
  await contract.step(units[5], async () => {
    await page.getByRole("button",{name:/^(优化产物|去审核|去验证|去发布|去挂载)$/}).click();
    await button("验证改进").click();
    await dialog().getByRole("link", { name: "补充评测用例" }).click();
    await expect(page).toHaveURL(
      /evaluation.*evolutionTask=105.*candidate=1052/,
    );
    await button("返回原候选").click();
    await expect(page).toHaveURL(/evolution\/105.*candidate=1052/);
    await expect(page.locator(".ant-drawer:visible").last()).toContainText(
      "monthly-report",
    );
    await validate(true, true);
    await approve();
    await mount();
    expect(Object.values(writes("/validate")[1].body.case_groups)).toEqual([
      [1],
      [2],
      [3],
      [4],
    ]);
    expect(writes("/validate")).toHaveLength(2);
    for (const surface of [page.locator("#root"), page.getByRole("dialog")]) {
      await expect(
        surface.getByRole("link", { name: "查看我的技能" }),
      ).toHaveAttribute("href", /resource-space.*skill.*mine/);
    }
    expect(bindings).toEqual({ agent: 8, workbench: 2052, other: 8 });
    await openMySkill(2052, "monthly-report", page.getByRole("dialog"));

    // Keep a separately validated candidate so the previous report is still
    // available on C1 while C2 must start with no approval or publication.
    const separate = suggestion(115, "auto", "Rename after validation");
    candidate(separate);
    await task(115);
    await page.getByRole("button",{name:/^(优化产物|去审核|去验证|去发布|去挂载)$/}).click();
    await validate(true);
    expect(writes("/1151/validate")[0].body).not.toHaveProperty("case_groups");
    await button("编辑候选").click();
    await dialog().locator('input[value="report-skill"]').fill("renamed-audit");
    await button("保存修改", dialog()).click();
    await expect.poll(() => writes("/1151/revisions").length).toBe(1);
    await page.reload();
    await expect(page.getByText("草稿 · 未验证").first()).toBeVisible();
    await page.getByRole("button",{name:/^(优化产物|去审核|去验证|去发布|去挂载)$/}).click();
    const drawer = page.locator(".ant-drawer:visible").last();
    await expect(drawer).toContainText("renamed-audit");
    await expect(button("验证改进", drawer)).toBeVisible();
    await expect(button(/^晋升/, drawer)).toHaveCount(0);
    await expect(button("挂载到工作台", drawer)).toHaveCount(0);
    await button("验证改进", drawer).click();
    await expect(button("验证改进", dialog())).toBeDisabled();
    expect(writes("/1151/validate")).toHaveLength(1);
    expect(writes("/1152/validate")).toHaveLength(0);
    expect(writes("/approve")).toHaveLength(2);
    expect(writes("/publish")).toHaveLength(2);
    expect(library.size).toBe(4);
    expect(bindings.workbench).toBe(2052);
  });
  await contract.step(units[6], async () => {
    const conflict = suggestion(107, "auto", "Late conflict");
    const c: any = candidate(conflict);
    c.target = c.approved_target = {
      kind: "workbench_mount",
      conversation_id: 42,
      expected_version: 3,
    };
    c.status = "APPROVED";
    c.actions = ["publish"];
    conflict.approved_candidate_id = c.candidate_id;
    conflict.candidate_status = "APPROVED";
    await task(107);
    await page.getByRole("button",{name:/^(优化产物|去审核|去验证|去发布|去挂载)$/}).click();
    await mount();
    const drawer = page.locator(".ant-drawer:visible").last();
    await expect(drawer).toContainText("#2071");
    await expect(drawer).toContainText("工作台配置已变更");
    await expect(
      page.locator(".ant-message-success").filter({ hasText: "操作已完成" }),
    ).toHaveCount(0);
    await page.reload();
    await expect(
      page.getByText("工作台配置已变更，请核对当前挂载。").first(),
    ).toBeVisible();
    await expect(page.getByText(/#2071/).first()).toBeVisible();
  });
  await contract.step(units[7], async () => {
    await expect(
      page.getByRole("link", { name: "查看我的技能" }),
    ).toHaveAttribute("href", /resource-space.*skill.*mine/);
    await openMySkill(2071, "report-skill");
    await chat();
    const partial = page
      .locator(".ant-card")
      .filter({ hasText: "Late conflict" })
      .last();
    await expect(partial).toContainText("#2071");
    await expect(partial).toContainText("工作台配置已变更");
    await expect(
      partial.getByRole("link", { name: "查看我的技能" }),
    ).toBeVisible();
    await task(109);
    await button("忽略建议").click();
    await confirm();
    await expect.poll(() => tasks.get(109).status).toBe("CANCELLED");
    await page.reload();
    await expect(button("忽略建议")).toHaveCount(0);
    await chat();
    await expect(page.getByText("Late conflict").first()).toBeVisible();
    await expect(page.getByText("Dismiss monthly")).toHaveCount(0);
  });
  const checks = [
    () => {
      expect(writes("/from-trace")).toHaveLength(0);
      expect(writes("/evolution/tasks")).toHaveLength(0);
      expect(writes("/109/dismiss")).toHaveLength(1);
      expect(writes("/online-evolution").map((x) => x.body.enabled)).toEqual([true, false, true]);
    },
    () => expect(candidates.get(1031).delta.before).toBe(original),
    () => expect([bindings.agent, bindings.other]).toEqual([8, 8]),
    () =>
      expect(writes("/revisions")[0].body.value.name).toBe("monthly-report"),
    () =>
      expect(
        writes("/publish").filter((x) => x.path.includes("/1071/")),
      ).toHaveLength(1),
  ];
  for (const [i, id] of contract.expectedIds("assertions").entries())
    await contract.assertion(id, async () => checks[i]());
});
