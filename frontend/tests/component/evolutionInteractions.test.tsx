// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useValidationSettings } from "@/components/evolution/ValidationSettings";
import { useState, type ReactNode } from "react";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App, ConfigProvider } from "antd";
import { vi, expect, it, beforeEach } from "vitest";
import { Diagnosis, DiagnosisResults } from "@/components/evolution/Diagnosis";
import { expectation, selectedSeed, readable } from "@/lib/diagnosis";
import { formRequest } from "@/lib/evolution";
import { DiagnosisProvider, useDiagnosis } from "@/hooks/evolution/diagnosis";
import EvolutionPage from "@/app/evolution/page";
import { TraceActions } from "@/app/observability/components/ReplySelection";
import { ScopePicker, StartTask } from "@/components/evolution/StartTask";
import { WorkbenchRefresh } from "@/hooks/evolution/useEvolution";
import { Verification } from "@/components/evolution/Evidence";
import { TaskBadge, TaskView } from "@/components/evolution/TaskView";
import {
  Feedback,
  ReplyActions,
  EvolutionConversation,
  EvolutionSwitch,
} from "@/components/evolution/Conversation";
import {
  ConversationDetailContext,
  createConversationDetailLoader,
} from "@/lib/conversationDetails";
import { AgentInputs, EvaluationInputs } from "@/components/evolution/Inputs";
import { VersionContents } from "@/components/evolution/VersionContents";
import type { Change, StartValues, Preview, TaskRow } from "@/types/evolution";
import type { AgentVersionDetail } from "@/services/agentVersionService";

vi.mock("@assistant-ui/react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@assistant-ui/react")>()),
  useAuiState: (select: (state: unknown) => unknown) =>
    select({
      message: {
        status: { type: "complete" },
        metadata: {
          custom: { evolutionReply: { conversationId: 3, runId: "run-8" } },
        },
      },
    }),
}));

const api = vi.hoisted(() => ({
  locale: "en",
  analyze: vi.fn(),
  diagnosisHistory: vi.fn(),
  diagnosisDetail: vi.fn(),
  diagnosisCase: vi.fn(),
  reportAnswers: vi.fn(),
  tracePreview: vi.fn(),
  traceImport: vi.fn(),
  push: vi.fn(),
  task: vi.fn(),
  preview: vi.fn(),
  start: vi.fn(),
  candidate: vi.fn(),
  candidateAction: vi.fn(),
  updateOpinion: vi.fn(),
  sets: vi.fn(),
  agents: vi.fn(),
  versions: vi.fn(),
  getById: vi.fn(),
  tasks: vi.fn(),
  evaluators: vi.fn(),
  cases: vi.fn(),
  canAccessRoute: vi.fn(),
}));
vi.mock("@/services/evolutionService", () => ({ evolutionService: api }));
vi.mock("@/services/evaluationService", () => ({ evaluationService: api }));
vi.mock("@/services/conversationService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/conversationService")>()),
  conversationService: api,
}));
vi.mock("next/link", () => ({ default: "a" }));
vi.mock("next/navigation", () => ({
  useParams: () => ({ locale: api.locale }),
  useRouter: () => ({ push: api.push }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("react-i18next", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-i18next")>()),
  useTranslation: () => ({
    t: (key: string, params?: Record<string, string>) =>
      key.startsWith("evolution.frozen") && params
        ? [key.slice(10), params.count, params.total]
            .filter((v) => v != null)
            .join(" ")
        : key.slice(10) + (params?.candidate ? " " + params.candidate : ""),
  }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    isAuthzReady: true,
    canAccessRoute: api.canAccessRoute,
    user: { id: "owner", tenantId: "t", roles: ["OPS"] },
  }),
}));

function mount(element: ReactNode) {
  const qc = new QueryClient();
  return render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <App>
        <QueryClientProvider client={qc}>{element}</QueryClientProvider>
      </App>
    </ConfigProvider>
  );
}
function Scope() {
  const [value, set] = useState<StartValues>({});
  return (
    <ScopePicker
      value={value}
      change={(v) => set({ ...value, ...v })}
      preview={
        {
          component_options: [
            {
              component: "skill_content",
              available: false,
              reason: "no_bound_skill",
            },
          ],
        } as Preview
      }
    />
  );
}
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const checkbox = (name: string) => screen.getByRole("checkbox", { name });
it("selects only concrete fields and never grants presets through another field", () => {
  mount(<Scope />);
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(screen.getByText("tool_config")).toBeVisible();
  expect(screen.getByText("skill_script")).toBeVisible();
  fireEvent.click(screen.getByText("custom"));
  expect(screen.getAllByRole("checkbox")).toHaveLength(7);
  expect(checkbox("skill_script")).not.toBeChecked();
  fireEvent.click(checkbox("skill_script"));
  expect(checkbox("skill_script")).toBeChecked();
  expect(screen.queryByRole("checkbox", { name: /group\./ })).toBeNull();
  expect(checkbox("tool_config")).not.toBeChecked();
  for (const id of [
    "prompt",
    "skill_description",
    "tool_description",
    "tool_parameter_description",
  ]) {
    expect(checkbox(id)).not.toBeChecked();
    fireEvent.click(checkbox(id));
    expect(checkbox(id)).toBeChecked();
  }
  expect(checkbox("tool_config")).not.toBeChecked();
  expect(checkbox("skill_content")).toBeDisabled();
  fireEvent.click(checkbox("tool_config"));
  fireEvent.click(screen.getByText("auto"));
  expect(screen.queryByRole("checkbox")).toBeNull();
  fireEvent.click(screen.getByText("custom"));
  expect(checkbox("skill_script")).not.toBeChecked();
  expect(checkbox("tool_config")).not.toBeChecked();
});

const changes: Change[] = [
  {
    component: "prompt",
    field_path: "agent_info.prompt",
    before: "original",
    after: "rule",
  },
  {
    component: "tool_description",
    binding_id: 7,
    tool_id: 2,
    field_path: "description",
    before: "query",
    after: "bad",
  },
  {
    component: "tool_description",
    binding_id: 7,
    tool_id: 2,
    field_path: "description",
    before: "query",
    after: "currency",
  },
  {
    component: "skill_content",
    binding_id: 9,
    skill_id: 4,
    field_path: "content",
    before: "refund",
    after: "deduplicate",
  },
];
const attempts = changes.map(({ component, field_path, binding_id }, i) => ({
  candidate_id: i + 11,
  attempt_id: i + 1,
  attempt_no: i + 1,
  parent_id: [null, 11, 11, 13][i],
  phase: "FULL_EVAL",
  result: i === 1 ? "REJECTED" : "ACCEPTED",
  candidate_status: i === 1 ? "REJECTED" : "VALIDATED",
  component,
  field_path,
  binding_id,
}));
const task = {
  task_id: 5,
  agent_id: 3,
  base_version: 7,
  title: "test",
  kind: "offline",
  status: "COMPLETED",
  display_status: "pending_review",
  actions: [],
  candidate_count: 4,
  selected_candidate_id: 14,
  display_candidate_id: 14,
  attempts,
};
beforeEach(() => {
  api.locale = "en";
  api.canAccessRoute.mockReturnValue(false);
  api.analyze.mockClear();
  api.diagnosisHistory.mockReset().mockResolvedValue({ total: 0, items: [] });
  api.diagnosisDetail.mockReset();
  api.reportAnswers.mockReset();
  api.diagnosisCase.mockReset().mockResolvedValue({
    inputs: { query: "Look up delivery fee" },
    predict: { answer: "30" },
  });
  api.candidateAction.mockReset().mockResolvedValue({});
  api.task.mockResolvedValue(task);
  api.candidate.mockClear().mockImplementation(async (id: number) => ({
    candidate_id: id,
    task_id: 5,
    attempt_id: id - 10,
    status: id === 12 ? "REJECTED" : "VALIDATED",
    delta: changes[id - 11],
    cumulative_diff: [[0], [0, 1], [0, 2], [0, 2, 3]][id - 11].map(
      (i) => changes[i]
    ),
    actions: id === 12 ? [] : ["approve"],
    content_digest: "sha",
  }));
});
it.each([
  [4, "frozenAll 4"],
  [9, "frozenPartial 4 9"],
  [null, "frozenCount 4"],
] as const)(
  "keeps frozen coverage %s in the timeline and warns only for uncovered cases on the task",
  async (total, label) => {
    api.task.mockResolvedValue({
      ...task,
      evaluation_scope: {
        case_count: 4,
        available_case_count: total,
        focus_case_count: 2,
      },
    });
    mount(<TaskView id={5} />);
    await screen.findByText("test");
    expect(screen.getByText(/history \(/).closest("details")?.open).toBe(false);
    if (total === 9)
      expect(screen.getAllByText("frozenOutside 5")[0]).toBeVisible();
    else expect(screen.queryByText(/frozenOutside/)).toBeNull();
    const check = (container: HTMLElement) => {
      const scope = within(container);
      expect(scope.getByText(label)).toBeVisible();
      expect(scope.getByText("frozenFocus 2")).toBeVisible();
      if (total === 9) expect(scope.getByText("frozenOutside 5")).toBeVisible();
      else expect(scope.queryByText(/frozenOutside/)).toBeNull();
    };
    fireEvent.click(screen.getByText(/history \(/));
    check(screen.getByRole("group", { name: "rangeLabel" }));
  }
);

it("does not infer missing coverage from a historical candidate report", async () => {
  mount(<TaskView id={5} />);
  await screen.findByText("test");
  expect(screen.queryByRole("group", { name: "rangeLabel" })).toBeNull();
});

const full = {
  report_evaluation_id: 82,
  total: 3,
  before_passed: 2,
  after_passed: 3,
};
const success = "two_stage_improvement_confirmed";
const validation = {
  ...full,
  target: { report_evaluation_id: 81, total: 1, passed: 1 },
  full,
  reason: success,
};
it("shows validation once and confirms the target without repeating the report", async () => {
  api.canAccessRoute.mockReturnValue(true);
  api.candidate.mockResolvedValue({
    candidate_id: 14,
    task_id: 5,
    attempt_id: 4,
    status: "VALIDATED",
    delta: changes[3],
    cumulative_diff: [changes[3]],
    actions: ["approve"],
    content_digest: "sha",
    reason: success,
    validation,
  });
  mount(<TaskView id={5} />);
  const approve = await screen.findByText("approve", {}, { timeout: 6000 });
  expect(screen.getAllByText("report #82")).toHaveLength(1);
  fireEvent.click(screen.getByText(/history \(/));
  expect(screen.getByText("report #81")).toBeVisible();
  expect(screen.queryByText("validation")).toBeNull();
  expect(screen.getAllByText(success)).toHaveLength(1);
  expect(document.querySelector(".ant-alert-warning")).toBeNull();
  fireEvent.click(approve);
  const confirm = await screen.findByText("confirmApprove");
  const modal = within(confirm.closest<HTMLElement>('[role="dialog"]')!);
  expect(modal.queryByText(/report #8/)).toBeNull();
  await waitFor(() => expect(modal.getByText(/approvalTarget/)).toBeVisible());
  expect(modal.getByText(/100%/)).toHaveTextContent("3/3");
  expect(modal.queryByText("validation")).toBeNull();
  expect(document.querySelector(".ant-alert-warning")).toBeNull();
});

it("keeps a single rejection warning on joint validation and still supports flat reports", () => {
  const view = mount(
    <Verification
      validation={{ ...full, joint: full, reason: "joint_failed" }}
      reason="joint_failed"
    />
  );
  expect(screen.getByText("joint")).toBeVisible();
  expect(screen.queryByText("validation")).toBeNull();
  expect(
    screen.getByText("joint_failed").closest(".ant-alert-warning")
  ).toBeVisible();
  view.unmount();
  mount(<Verification validation={full} />);
  expect(screen.getByText("validation")).toBeVisible();
  expect(screen.getByText("2/3 → 3/3")).toBeVisible();
  expect(screen.getByText("66.7% → 100%")).toBeVisible();
});

it("compares full results to the starting version and keeps screening separate", () => {
  mount(
    <Verification
      overview
      validation={{
        ...validation,
        from_baseline: {
          ...full,
          before_passed: 1,
          improvements: [11, 12],
          regressions: [],
        },
        target: {
          total: 1,
          before_passed: 0,
          passed: 1,
          report_evaluation_id: 81,
        },
      }}
    />
  );
  const result = screen.getByRole("table", { name: "effect" });
  expect(result).toHaveTextContent("33.3%100%+66.7 pointsUnit");
  expect(result).toHaveTextContent("1/33/3+2");
  expect(screen.getByText("improvements 2")).toBeVisible();
  expect(screen.getByText("regressions 0")).toBeVisible();
  expect(screen.getByText("unchanged 1")).toBeVisible();
  expect(screen.queryByText("target_eval")).toBeNull();
  expect(screen.queryByText("full_eval")).toBeNull();
});

it("never presents screening alone as an overall improvement", () => {
  mount(<Verification overview validation={{ target: full, ...full }} />);
  expect(screen.getByText("partialValidation")).toBeVisible();
  expect(screen.queryByRole("table")).toBeNull();
});

it.each([true, false])(
  "pairs frozen answers by case only on expansion and with report access %s",
  async (allowed) => {
    api.canAccessRoute.mockReturnValue(allowed);
    api.reportAnswers.mockImplementation(
      async (id: number) =>
        new Map(
          id === 80
            ? [
                [42, { answer: "old B" }],
                [41, { answer: "old A" }],
              ]
            : [
                [
                  41,
                  { question: "Shipping?", expected: "zero", answer: "new A" },
                ],
              ]
        )
    );
    mount(
      <Verification
        overview
        validation={{
          ...validation,
          baseline: { total: 3, score: 0.5, report_evaluation_id: 80 },
          from_baseline: { ...full, score: 1 },
          case_changes: [{ case_id: 41, before: 0, after: 1, passed: true }],
        }}
      />
    );
    expect(api.reportAnswers).not.toHaveBeenCalled();
    expect(screen.queryByText("report #81")).toBeNull();
    expect(screen.getByText("meanScore").parentElement).toHaveTextContent(
      "0.51+0.5"
    );
    fireEvent.click(screen.getByText("compareCases"));
    expect(await screen.findByText("0 → 1")).toBeVisible();
    if (allowed) {
      const row = (await screen.findByText("Shipping?")).closest("tr");
      expect(row).toHaveTextContent("zeroold Anew A");
      expect(row).not.toHaveTextContent("old B");
      expect(screen.getByText("report #80").closest("a")).toHaveAttribute(
        "href",
        "/evaluation/80"
      );
      expect(screen.getByText("report #82").closest("a")).toHaveAttribute(
        "href",
        "/evaluation/82"
      );
    } else {
      expect(screen.queryByRole("link")).toBeNull();
      expect(api.reportAnswers).not.toHaveBeenCalled();
    }
  }
);

it("does not compute a change from a smaller joint control group", () => {
  mount(<Verification overview validation={{ joint: full }} />);
  expect(screen.getByText("incompleteComparison")).toBeVisible();
  expect(screen.queryByText("66.7%")).toBeNull();
});

it("does not show a result as an overall gain when there are no measurements", () => {
  mount(
    <Verification overview validation={{ full: { total: 0, passed: 0 } }} />
  );
  expect(screen.getByText("incompleteComparison")).toBeVisible();
  expect(screen.queryByRole("table")).toBeNull();
});

it("does not infer a pass rate or comparison when data is incomplete", () => {
  mount(
    <Verification
      validation={{
        full: { total: 0, passed: 0, score: 0 },
        target: { total: 3, passed: 1 },
      }}
    />
  );
  expect(screen.getByText("33.3%")).toBeVisible();
  expect(screen.queryByText(/→|NaN|Infinity|^0%$/)).toBeNull();
  expect(screen.getByText("0")).toBeVisible();
});

it("keeps a warning alongside a successful validation when there is no rejection", () => {
  mount(
    <Verification
      validation={{ ...full, joint: full, reason: "joint_passed" }}
      reason="Please confirm the exchange rate"
    />
  );
  expect(
    screen.getByText("joint_passed").closest(".ant-alert-success")
  ).toBeVisible();
  expect(
    screen
      .getByText("Please confirm the exchange rate")
      .closest(".ant-alert-warning")
  ).toBeVisible();
});

it("distinguishes reviewer rejection from automatic validation failure on each candidate", () => {
  const failed = { ...validation, reason: "joint_failed" };
  mount(
    <>
      <TaskBadge
        task={
          {
            ...task,
            display_status: "completed",
            candidate_status: "REJECTED",
            validation_summary: validation,
          } as TaskRow
        }
      />
      <TaskBadge
        task={
          {
            ...task,
            display_status: "completed",
            candidate_status: "REJECTED",
            validation_summary: failed,
          } as TaskRow
        }
      />
      <Verification validation={failed} candidateStatus="REJECTED" />
      <Verification
        validation={{ ...full, joint: full, reason: "joint_passed" }}
        candidateStatus="REJECTED"
      />
    </>
  );
  expect(screen.getAllByText("reviewRejected")).toHaveLength(1);
  expect(screen.getByText("completed")).toBeVisible();
  expect(screen.getByText("reviewRejectedAfterPass")).toBeVisible();
  expect(
    screen.getByText("joint_failed").closest(".ant-alert-warning")
  ).toBeVisible();
  expect(document.querySelector(".ant-alert-success")).toBeNull();
});

it("preserves the rejected review with its reports and does not restore earlier approval actions", async () => {
  api.canAccessRoute.mockReturnValue(true);
  api.task.mockResolvedValue({
    ...task,
    display_status: "completed",
    candidate_status: "REJECTED",
    validation_summary: validation,
    stop_reason: success,
    attempts: attempts.map((a) =>
      a.candidate_id === 14 ? { ...a, candidate_status: "REJECTED" } : a
    ),
  });
  api.candidate.mockImplementation(async (id: number) => ({
    candidate_id: id,
    task_id: 5,
    attempt_id: id - 10,
    status: id === 14 ? "REJECTED" : "VALIDATED",
    delta: changes[id - 11],
    cumulative_diff: [changes[id - 11]],
    actions: id === 14 ? [] : ["approve"],
    reason: id === 14 ? "Please confirm the exchange rate" : success,
    validation,
  }));
  mount(<TaskView id={5} />);
  await screen.findByText("Please confirm the exchange rate");
  expect(screen.getAllByText("reviewRejectedAfterPass")).toHaveLength(2);
  expect(screen.getByText("report #82")).toBeVisible();
  expect(screen.queryByText(success)).toBeNull();
  expect(screen.queryByText("artifacts")).toBeNull();
  expect(document.querySelector(".ant-alert-success")).toBeNull();
  expect(screen.queryByText(/approve/)).toBeNull();
  expect(api.candidate).toHaveBeenCalledTimes(1);
});
it("keeps the online draft timeline focused on actions and outcomes", async () => {
  const evidence = [
    { trajectory_id: "internal-trace", span_id: "internal-span" },
  ];
  const delta = {
    component: "new_skill",
    field_path: "SKILL.md",
    before: null,
    after: {
      name: "shipping",
      description: "cold chain",
      content: "full draft text",
    },
  };
  api.task.mockResolvedValue({
    ...task,
    kind: "online",
    display_status: "draft",
    suggestion: { summary: "shipping fees", requirements: "long requirements" },
    attempts: [
      {
        attempt_id: 1,
        attempt_no: 0,
        phase: "DIAGNOSING",
        result: "NO_CHANGE",
        evidence,
      },
      {
        ...attempts[3],
        phase: "GENERATING",
        component: "new_skill",
        candidate_status: "DRAFT",
        result: null,
        rationale: "shipping fees",
        evidence,
      },
    ],
  });
  api.candidate.mockResolvedValue({
    candidate_id: 14,
    task_id: 5,
    status: "DRAFT",
    delta,
    cumulative_diff: [delta],
    actions: [],
  });
  mount(<TaskView id={5} />);
  fireEvent.click(await screen.findByText(/history \(/));
  const timeline = await screen.findByRole("list", { name: "history" });
  expect(within(timeline).getByText("identified")).toBeVisible();
  expect(within(timeline).getByText("draft")).toBeVisible();
  expect(timeline.querySelector("[aria-expanded]")).toBeNull();
  expect(timeline).not.toHaveTextContent(
    /evidence|internal-trace|shipping fees|long requirements|full draft text/
  );
  expect(within(timeline).queryByText("viewArtifact")).toBeNull();
  expect(screen.queryByText("artifacts")).toBeNull();
  expect(await screen.findByText("full draft text")).toBeVisible();
});
it("shows completed attempt names and links to each validation report only once", async () => {
  api.canAccessRoute.mockReturnValue(true);
  api.task.mockResolvedValue({
    ...task,
    kind: "online",
    stop_reason: success,
    validation_summary: validation,
    attempts: [
      { ...attempts[0], phase: "GENERATING", result: null },
      { ...attempts[3], report_evaluation_id: 82 },
    ],
  });
  api.candidate.mockResolvedValue({
    candidate_id: 14,
    task_id: 5,
    reason: success,
    cumulative_diff: [changes[3]],
    validation,
  });
  mount(<TaskView id={5} />);
  await screen.findByText("generationStage", {}, { timeout: 6000 });
  expect(screen.queryByText("generating")).toBeNull();
  expect(screen.getAllByText(success)).toHaveLength(1);
  expect(screen.getAllByText("report #82")).toHaveLength(1);
  expect(document.querySelector(".ant-alert-warning")).toBeNull();
});

const traceSources = [11, 12].map((assistant_message_id) => ({
  conversation_id: 8,
  assistant_message_id,
  reply_revision: 1,
  feedback_revision: 0,
}));

async function openTraceReview(versions: number[]) {
  const sources = traceSources.slice(0, versions.length);
  api.canAccessRoute.mockReturnValue(true);
  api.tracePreview.mockReset().mockResolvedValue({
    drafts: sources.map((source, i) => ({
      source,
      agent_id: 3,
      agent_version_no: versions[i],
      inputs: { query: "query " + i },
      answer: "incorrect response",
      opinion_flag: i === 0 ? "N" : null,
      comment: i === 0 ? "Rechecked and correct" : null,
      label: { answer: "" },
    })),
    missing: [],
  });
  api.traceImport.mockReset().mockResolvedValue({
    evaluation_set_id: 15,
    added_case_ids: versions.map((_, i) => 41 + i),
    skipped_sources: [],
  });
  api.start.mockReset().mockResolvedValue({ task_id: 87 });
  api.push.mockReset();
  api.agents.mockResolvedValue([{ agent_id: 3, name: "Reporting" }]);
  api.versions.mockResolvedValue([{ version_no: 7, status: "PUBLISHED" }]);
  api.sets.mockResolvedValue([
    { evaluation_set_id: 15, name: "Trace set", case_count: 3 },
  ]);
  api.evaluators.mockResolvedValue([
    { evaluator_id: 4, name: "Accuracy", status: "PUBLISHED" },
  ]);
  mount(<TraceActions sources={sources} />);
  expect(screen.queryByText("startOffline")).toBeNull();
  fireEvent.click(button("convert"));
  await screen.findByText("query 0");
  expect(api.tracePreview).toHaveBeenCalledWith(sources, undefined);
  fireEvent.click(screen.getByText("newSet"));
  fireEvent.change(screen.getByPlaceholderText("newSetName"), {
    target: { value: "Trace set" },
  });
  expect(screen.queryByText("reviewed")).toBeNull();
  expect(
    screen.getAllByRole("textbox", { name: "referenceOptional" })[0]
  ).toHaveValue("");
  expect(button("import")).toBeEnabled();
  expect(api.traceImport).not.toHaveBeenCalled();
}

it("labels the source dialogue and keeps feedback separate from the reference answer", async () => {
  await openTraceReview([7, 8]);
  const rows = screen
    .getAllByText("diagnosis.question")
    .map((label) => within(label.closest("dl")!));
  expect(rows).toHaveLength(2);
  expect(
    rows[0].getByText("diagnosis.question").nextElementSibling
  ).toHaveTextContent("query 0");
  expect(
    rows[0].getByText("reviewAnswer").nextElementSibling
  ).toHaveTextContent("incorrect response");
  expect(
    rows[0].getByText("reviewRating").nextElementSibling
  ).toHaveTextContent("N");
  expect(
    rows[0].getByText("reviewComment").nextElementSibling
  ).toHaveTextContent("Rechecked and correct");
  expect(rows[1].queryByText("reviewRating")).toBeNull();
  expect(rows[1].queryByText("reviewComment")).toBeNull();
  const fields = screen.getAllByRole("textbox", { name: "referenceOptional" });
  fireEvent.click(
    screen.getAllByRole("button", { name: "useOriginalAnswer" })[0]
  );
  expect(fields[0]).toHaveValue("incorrect response");
  expect(fields[1]).toHaveValue("");
  expect(screen.getAllByText("criteriaPending")).toHaveLength(1);
});

it("confirms pending cases in one batch and only opens the destination", async () => {
  await openTraceReview([7, 8]);
  fireEvent.click(screen.getAllByText("removeCase")[0]);
  fireEvent.click(button("import"));
  await waitFor(() =>
    expect(api.push).toHaveBeenCalledWith("/evaluation?tab=sets&set=15")
  );
  expect(api.traceImport.mock.calls[0][0].cases).toMatchObject([
    {
      source: traceSources[1],
      label: { answer: "" },
      review: "human_verified",
    },
  ]);
  expect(api.start).not.toHaveBeenCalled();
});

it("only adopts an original answer explicitly and preserves restored edits", async () => {
  await openTraceReview([7]);
  fireEvent.click(button("useOriginalAnswer"));
  fireEvent.click(button("removeCase"));
  expect(button("import")).toBeDisabled();
  fireEvent.click(button("restoreCase"));
  fireEvent.click(screen.getByText("reviewExtras"));
  fireEvent.change(
    await screen.findByRole("textbox", { name: "scoreRequirements" }),
    { target: { value: " one \n\n two " } }
  );
  fireEvent.click(button("import"));
  await waitFor(() => expect(api.traceImport).toHaveBeenCalled());
  expect(api.traceImport.mock.calls[0][0].cases[0].label).toEqual({
    answer: "incorrect response",
    requirements: ["one", "two"],
  });
});

it("does not open a task if all replies are skipped", async () => {
  await openTraceReview([7]);
  api.traceImport.mockResolvedValueOnce({
    evaluation_set_id: 15,
    added_case_ids: [],
    skipped_sources: [traceSources[0]],
  });
  fireEvent.click(button("import"));
  await waitFor(() =>
    expect(api.push).toHaveBeenCalledWith("/evaluation?tab=sets&set=15")
  );
  expect(api.start).not.toHaveBeenCalled();
});

it("does not offer offline creation without access to the task center", () => {
  api.canAccessRoute.mockImplementation((path) => path !== "/evolution");
  mount(<TraceActions sources={traceSources} />);
  expect(screen.queryByText("startOffline")).toBeNull();
  expect(button("convert")).toBeEnabled();
});

it("keeps priority cases in a partial evaluation and restores all cases without dropping focus", async () => {
  api.agents.mockResolvedValue([{ agent_id: 3, name: "Reporting" }]);
  api.versions.mockResolvedValue([{ version_no: 7, status: "PUBLISHED" }]);
  api.sets.mockResolvedValue([
    { evaluation_set_id: 15, name: "test cases", case_count: 3 },
  ]);
  api.evaluators.mockResolvedValue([
    { evaluator_id: 4, name: "primary", status: "PUBLISHED" },
  ]);
  api.cases.mockResolvedValue(
    [41, 42, 43].map((id) => ({
      evaluation_set_case_id: id,
      inputs: { query: "case " + id },
      label: { answer: "expected " + id },
    }))
  );
  api.preview.mockReset().mockImplementation(async (args) => ({
    available_case_count: 3,
    case_count: args.case_ids?.length ?? 3,
    prefix_case_ids: [],
    resolved_components: ["prompt"],
    component_options: [],
    can_start: true,
    reasons: [],
    config_digest: "frozen",
  }));
  mount(
    <StartTask
      seed={{
        agent_id: 3,
        agent_version_no: 7,
        evaluation_set_id: 15,
        primary_evaluator_id: 4,
        title: "monthly",
      }}
      onClose={vi.fn()}
    />
  );
  const lastPreview = () => api.preview.mock.calls.at(-1)?.[0];
  await waitFor(() => expect(lastPreview()?.evaluation_set_id).toBe(15));
  expect(lastPreview().case_ids).toBeUndefined();
  fireEvent.click(button("selectFocus"));
  await screen.findByText("case 41");
  fireEvent.change(screen.getByRole("textbox", { name: "caseSearch" }), {
    target: { value: "expected 42" },
  });
  expect(screen.queryByText("case 41")).toBeNull();
  fireEvent.click(button("selectAll"));
  fireEvent.click(button("confirmCases"));
  await waitFor(() => expect(lastPreview().focus_case_ids).toEqual([42]));
  expect(lastPreview().case_ids).toBeUndefined();
  fireEvent.click(screen.getByText("advanced"));
  fireEvent.click(await screen.findByRole("radio", { name: "subset" }));
  await waitFor(() => expect(lastPreview().case_ids).toEqual([42]));
  fireEvent.click(button("selectRange"));
  expect(
    await screen.findByRole("checkbox", { name: "caseNo #42" })
  ).toBeDisabled();
  fireEvent.click(checkbox("caseNo #41"));
  fireEvent.click(button("confirmCases"));
  await waitFor(() =>
    expect(lastPreview().case_ids.slice().sort()).toEqual([41, 42])
  );
  fireEvent.click(button("selectFocus"));
  fireEvent.click(await screen.findByRole("checkbox", { name: "caseNo #43" }));
  fireEvent.click(button("confirmCases"));
  await waitFor(() =>
    expect(lastPreview().case_ids.slice().sort()).toEqual([41, 42, 43])
  );
  fireEvent.click(screen.getByRole("radio", { name: "allCases" }));
  await waitFor(() => expect(lastPreview().case_ids).toBeUndefined());
  expect(lastPreview().focus_case_ids).toEqual([42, 43]);
  fireEvent.click(button("clearFocus"));
  await waitFor(() => expect(lastPreview().focus_case_ids).toEqual([]));
}, 40000);

it.each([true, false])(
  "separates historical and current coverage, prefix turns and the start budget (report %s)",
  async (fromReport) => {
    api.agents.mockResolvedValue([{ agent_id: 3, name: "Reporting" }]);
    api.versions.mockResolvedValue([{ version_no: 7, status: "PUBLISHED" }]);
    api.sets.mockResolvedValue([
      { evaluation_set_id: 15, name: "test cases", case_count: 8 },
    ]);
    api.evaluators.mockResolvedValue([
      { evaluator_id: 4, name: "primary", status: "PUBLISHED" },
    ]);
    api.cases.mockResolvedValue([
      { evaluation_set_case_id: 43, inputs: { query: "turn three" } },
    ]);
    api.preview.mockResolvedValue({
      source_case_count: fromReport ? 6 : null,
      available_case_count: 8,
      case_count: fromReport ? 1 : 8,
      prefix_case_ids: fromReport ? [41, 42] : [],
      baseline_runs: fromReport ? 3 : 8,
      min_agent_runs: fromReport ? 7 : 17,
      run_estimate: fromReport ? 21 : 56,
      resolved_components: ["prompt"],
      component_options: [],
      can_start: !fromReport,
      reasons: fromReport ? ["budget_insufficient"] : [],
      core: "default",
      runtime_build: "build-1",
      config_digest: "digest",
    });
    mount(
      <StartTask
        seed={{
          title: "monthly",
          source_evaluation_id: fromReport ? 30 : undefined,
          agent_id: 3,
          agent_version_no: 7,
          case_ids: fromReport ? [43] : undefined,
          evaluation_set_id: 15,
          primary_evaluator_id: 4,
          max_agent_runs: fromReport ? 6 : undefined,
        }}
        onClose={vi.fn()}
      />
    );
    expect(await screen.findByText("availableCases 8")).toBeVisible();
    if (fromReport) {
      expect(screen.getByText("sourceCases 6")).toBeVisible();
      expect(screen.getByText("coveredCases 1")).toBeVisible();
      expect(screen.getByText(/#41, #42/)).toBeVisible();
      expect(screen.getByText("baselineRuns 3")).toBeVisible();
      expect(screen.getByText("minimumRuns 7")).toBeVisible();
      expect(screen.getByText("budgetLimit 6")).toBeVisible();
      expect(screen.getByText("estimatedRuns 21")).toBeVisible();
      expect(button("start")).toBeDisabled();
    } else {
      expect(screen.queryByText(/sourceCases/)).toBeNull();
      expect(screen.queryByText(/prefixCases/)).toBeNull();
      expect(screen.getByText("coveredCases 8")).toBeVisible();
      expect(screen.getByText("budgetLimit unlimited")).toBeVisible();
      expect(button("start")).toBeEnabled();
    }
    expect(api.start).not.toHaveBeenCalled();
  }
);
it.each([null, 18])(
  "shows zero consumption and the exact task limit %s independently",
  async (cap) => {
    api.task.mockResolvedValue({
      ...task,
      max_agent_runs: cap,
      consumed_runs: 0,
      attempts: [{ ...attempts[3], run_count: 0 }],
    });
    mount(<TaskView id={5} />);
    expect(await screen.findByText("consumedRuns 0")).toBeVisible();
    expect(screen.queryByText("attemptRuns 0")).toBeNull();
    expect(
      screen.getByText("budgetLimit " + (cap ?? "unlimited"))
    ).toBeVisible();
  }
);
it("offers a new baseline for a stale offline run, keeping the original report available without retrying", async () => {
  api.canAccessRoute.mockReturnValue(true);
  api.agents.mockResolvedValue([]);
  api.versions.mockResolvedValue([]);
  api.sets.mockResolvedValue([]);
  api.evaluators.mockResolvedValue([]);
  api.task.mockResolvedValue({
    ...task,
    agent_version_no: 7,
    source_summary: { evaluation_set_id: 15 },
    status: "FAILED",
    display_status: "stale",
    stop_reason: "runtime_mismatch",
    selected_candidate_id: null,
    candidate_count: 0,
    actions: [],
    attempts: [
      {
        attempt_id: 1,
        attempt_no: 0,
        phase: "BASELINE",
        result: "INCONCLUSIVE",
        report_evaluation_id: 19,
      },
    ],
  });
  mount(<TaskView id={5} />);
  expect(await screen.findByText("runtime_mismatch")).toBeVisible();
  expect(screen.getByText("report #19")).toHaveAttribute(
    "href",
    "/evaluation/19"
  );
  expect(screen.queryByRole("button", { name: "retry" })).toBeNull();
  fireEvent.click(button("rebuildBaseline"));
  expect(await screen.findByDisplayValue("test")).toBeVisible();
  expect(button("start")).toBeDisabled();
});
const gaps = [
  { issue_id: "auth-3", reason: "runtime_enforcement_required" },
  { issue_id: "tool-8", reason: "no_observed_field" },
  { issue_id: "score-2", reason: "no_improvable_target" },
];
const lastAttempt = {
  attempt_id: 8,
  attempt_no: 5,
  phase: "DIAGNOSING",
  result: "NO_CHANGE",
  reason: "no_supported_issue",
  gaps,
};
it("shows the final diagnosis gaps beside the stop reason even with an earlier selected candidate", async () => {
  api.canAccessRoute.mockReturnValue(true);
  api.task.mockResolvedValue({
    ...task,
    stop_reason: "no_supported_issue",
    attempts: [
      {
        ...attempts[0],
        gaps: [{ issue_id: "old-1", reason: "no_improvable_target" }],
      },
      ...attempts.slice(1),
      lastAttempt,
    ],
  });
  mount(<TaskView id={5} />);
  const list = await screen.findByRole(
    "list",
    { name: "diagnosticGaps" },
    { timeout: 5000 }
  );
  expect(within(list).getAllByRole("listitem")).toHaveLength(3);
  for (const gap of gaps) {
    expect(
      within(list).getByText(gap.issue_id).closest("li")
    ).toHaveTextContent(gap.reason);
  }
  expect(screen.queryByText("old-1")).toBeNull();
  fireEvent.click(screen.getByText(/history \(/));
  fireEvent.click(screen.getAllByText("full_eval")[0]);
  expect(await screen.findByText("old-1")).toBeVisible();
});

it.each([
  { access: true, provided: false },
  { access: false, provided: true },
])(
  "hides diagnosis gaps without authorized details ($access, $provided)",
  async ({ access, provided }) => {
    api.canAccessRoute.mockReturnValue(access);
    api.task.mockResolvedValue({
      ...task,
      stop_reason: "no_supported_issue",
      selected_candidate_id: null,
      attempts: [{ ...lastAttempt, gaps: provided ? gaps : undefined }],
    });
    mount(<TaskView id={5} />);
    expect(
      await screen.findByRole("alert", {}, { timeout: 5000 })
    ).toHaveTextContent("no_supported_issue");
    fireEvent.click(screen.getByText("diagnosisStage"));
    expect(screen.queryByRole("list", { name: "diagnosticGaps" })).toBeNull();
    expect(screen.queryByText("auth-3")).toBeNull();
  }
);

it("links to the approved destination when a new workbench skill ships to another agent", async () => {
  api.canAccessRoute.mockReturnValue(true);
  const release = { agent_version_no: 9, skill_id: 15 };
  api.task.mockResolvedValue({
    ...task,
    kind: "online",
    approved_candidate_id: 14,
    source_summary: { conversation_id: 81, workbench_version: 3 },
    release,
  });
  api.candidate.mockResolvedValue({
    task_id: 5,
    candidate_id: 14,
    status: "PUBLISHED",
    approved_target: { kind: "agent_version", agent_id: 44, base_version: 8 },
    release,
    cumulative_diff: [changes[3]],
    actions: [],
  });
  mount(<TaskView id={5} />);
  const versions = await screen.findByRole(
    "link",
    { name: "versions" },
    { timeout: 5000 }
  );
  await waitFor(() =>
    expect(versions).toHaveAttribute(
      "href",
      expect.stringContaining("/agents/44?versions=1")
    )
  );
  expect(screen.queryByText("destination")).toBeNull();
  expect(screen.getByRole("link", { name: "goChat" })).toHaveAttribute(
    "href",
    "/newchat?agent_id=44"
  );
  expect(screen.getByRole("link", { name: "production" })).toHaveAttribute(
    "href",
    expect.stringContaining("agent_id=44&agent_version_no=9")
  );
  expect(screen.getByRole("link", { name: "traceSource" })).toHaveAttribute(
    "href",
    expect.stringContaining("conversation_id=81")
  );
});

it.each([
  [1, false],
  [2, true],
])(
  "validates an existing workbench binding only with a separate control case, case count %i",
  async (count, allowed) => {
    api.sets.mockResolvedValue([{ evaluation_set_id: 10, name: "demo" }]);
    api.evaluators.mockResolvedValue([
      { evaluator_id: 7, name: "quality", status: "PUBLISHED" },
    ]);
    api.cases.mockResolvedValue(
      Array.from({ length: count as number }, (_, i) => ({
        evaluation_set_case_id: i + 1,
        inputs: { query: "case " + (i + 1) },
      }))
    );
    api.task.mockResolvedValue({
      ...task,
      kind: "online",
      source_summary: { conversation_id: 81, workbench_version: 3 },
    });
    api.candidate.mockResolvedValue({
      task_id: 5,
      candidate_id: 14,
      status: "DRAFT",
      content_digest: "sha",
      delta: changes[3],
      cumulative_diff: [changes[3]],
      actions: ["validate"],
      validation: {
        evaluation_set_id: 10,
        primary_evaluator_id: 7,
        target_ids: [1],
      },
    });
    mount(<TaskView id={5} />);
    fireEvent.click(await screen.findByText("validate", {}, { timeout: 5000 }));
    const hint = await screen.findByText("validateHint", {}, { timeout: 5000 });
    const dialog = within(hint.closest<HTMLElement>('[role="dialog"]')!);
    expect(dialog.queryByRole("radio", { name: "agent_version" })).toBeNull();
    expect(dialog.getByText("controlHint")).toBeInTheDocument();
    const submit = dialog.getByRole("button", { name: "validate" });
    if (!allowed) {
      expect(submit).toBeDisabled();
      return;
    }
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);
    await waitFor(() =>
      expect(api.candidateAction).toHaveBeenCalledWith(
        expect.anything(),
        "validate",
        expect.objectContaining({
          target: {
            kind: "workbench_mount",
            conversation_id: 81,
            expected_version: 3,
            skill_id: 4,
          },
          target_case_ids: [1],
        })
      )
    );
  }
);
it("refreshes an open candidate on validation completion without reopening the drawer", async () => {
  api.task.mockResolvedValueOnce({
    ...task,
    status: "RUNNING",
    attempts: attempts.map((a) =>
      a.candidate_id === 14
        ? { ...a, candidate_status: "DRAFT", result: null }
        : a
    ),
  });
  api.candidate.mockResolvedValueOnce({
    candidate_id: 14,
    task_id: 5,
    attempt_id: 4,
    status: "DRAFT",
    delta: changes[3],
    cumulative_diff: [changes[3]],
    actions: [],
    content_digest: "sha",
  });
  mount(<TaskView id={5} />);
  await screen.findByText("deduplicate");
  expect(screen.queryByText("approve")).toBeNull();
  expect(
    await screen.findByText("approve", {}, { timeout: 7000 })
  ).toBeVisible();
  expect(api.candidateAction).not.toHaveBeenCalled();
});
it("shows rates only for complete baseline comparisons and links authorized source steps", async () => {
  api.canAccessRoute.mockReturnValue(true);
  const step = {
    trajectory_id: "t",
    conversation_id: 7,
    node_id: "step",
    name: "lookup",
  };
  const delta = {
    ...changes[0],
    origin: { attempt_no: 1, operation: "trace_first", evidence: [step] },
  };
  api.candidate.mockResolvedValue({
    candidate_id: 14,
    task_id: 5,
    delta,
    cumulative_diff: [delta],
    actions: [],
    validation: {
      full,
      baseline: { score: 0.5, after_passed: 1, total: 2 },
      from_baseline: { score: 1, after_passed: 2, total: 2 },
    },
  });
  mount(<TaskView id={5} />);
  expect(await screen.findByText("50%")).toBeVisible();
  expect(screen.getByText("100%")).toBeVisible();
  expect(screen.queryByText("partialValidation")).toBeNull();
  expect(screen.getByText(/lookup/)).toBeVisible();
});
it.each(["DRAFT", "VALIDATED", "APPROVED"])(
  "hides trials and live chat before publication (%s)",
  async (status) => {
    api.canAccessRoute.mockReturnValue(true);
    api.candidate.mockResolvedValue({
      task_id: 5,
      candidate_id: 14,
      status,
      actions: status === "APPROVED" ? ["publish"] : ["trial"],
      delta: changes[0],
      cumulative_diff: [changes[0]],
    });
    mount(<TaskView id={5} />);
    await screen.findByText("before");
    expect(screen.queryByText("tryCandidate")).toBeNull();
    expect(screen.queryByRole("link", { name: "goChat" })).toBeNull();
    expect(screen.queryByText("artifacts")).toBeNull();
    expect(screen.queryByText("trial")).toBeNull();
    expect(api.candidateAction).not.toHaveBeenCalled();
  }
);

it.each([
  [true, 7, "/newchat?agent_id=3"],
  [false, 8, null],
] as const)(
  "uses the live agent after release, including rollback (access %s)",
  async (allowed, current, href) => {
    api.canAccessRoute.mockReturnValue(allowed);
    api.task.mockResolvedValue({
      ...task,
      display_status: "published",
      production_version: current,
      release: { agent_version_no: 8 },
    });
    mount(<TaskView id={5} />);
    await screen.findByText("test");
    const link = screen.queryByRole("link", { name: "goChat" });
    if (href) {
      expect(link).toHaveAttribute("href", href);
      expect(screen.getByText("live v7")).toBeVisible();
      expect(screen.getByText("published v8")).toBeVisible();
      expect(screen.queryByRole("button", { name: "approve" })).toBeNull();
    } else expect(link).toBeNull();
  }
);

it.each([true, false])(
  "requires a successful workbench mount for chat (mounted %s)",
  async (mounted) => {
    api.canAccessRoute.mockReturnValue(true);
    api.task.mockResolvedValue({
      ...task,
      kind: "online",
      display_status: mounted ? "mounted" : "unbound",
      release: mounted
        ? { workbench_version: 4 }
        : { skill_id: 9, reason: "workbench_changed" },
      source_summary: { conversation_id: 81, workbench_version: 3 },
    });
    mount(<TaskView id={5} />);
    await screen.findByText("test");
    const link = screen.queryByRole("link", { name: "goChat" });
    if (mounted)
      expect(link).toHaveAttribute("href", "/workbench?conversation_id=81");
    else expect(link).toBeNull();
  }
);

it("never fetches a historical candidate when the display id is absent", async () => {
  api.task.mockResolvedValue({ ...task, display_candidate_id: null });
  mount(<TaskView id={5} resume={{ candidateId: 11 }} />);
  await screen.findByText("noChange");
  expect(api.candidate).not.toHaveBeenCalled();
});
it("ignores historical ids and only approves the designated candidate", async () => {
  api.candidateAction.mockResolvedValue({ status: "APPROVED" });
  mount(<TaskView id={5} resume={{ candidateId: 11 }} />);
  fireEvent.click(await screen.findByText("approve"));
  expect(api.candidate).toHaveBeenCalledTimes(1);
  expect(api.candidate).toHaveBeenCalledWith(14);
  expect(screen.queryByText("bad")).toBeNull();
  fireEvent.click(button("revert"));
  expect(api.candidateAction).not.toHaveBeenCalled();
  fireEvent.click(button("approve"));
  fireEvent.click(button("confirmApprove"));
  await waitFor(() => expect(api.candidateAction).toHaveBeenCalledTimes(1));
  expect(api.candidateAction.mock.calls[0]).toMatchObject([
    { candidate_id: 14 },
    "approve",
    { target: { agent_id: 3, base_version: 7 } },
  ]);
});
it("opens only the current result from a version without altering the active tool tab", async () => {
  api.canAccessRoute.mockReturnValue(true);
  const detail = {
    name: "A",
    tools: [
      {
        tool_instance_id: 1,
        description_override: "query unit",
        visible_params: { top_k: 5 },
        params: { secret: "hidden value" },
      },
    ],
    skills: [],
    evolution_source: { task_id: 5, candidate_id: 11 },
  } as unknown as AgentVersionDetail;
  mount(<VersionContents agentId={3} version={8} tab="tool" detail={detail} />);
  fireEvent.click(button("versionContent"));
  expect(screen.queryByText(/hidden value/)).toBeNull();
  const link = screen
    .getAllByRole("link", { name: "versionArtifacts" })
    .at(-1)!;
  expect(link).toHaveAttribute("href", "/evolution/5");
  expect(link).toHaveAttribute("target", "_blank");
  expect(api.candidate).not.toHaveBeenCalled();
  await waitFor(() => expect(screen.getByText(/query unit/)).toBeVisible(), {
    timeout: 5000,
  });
  expect(screen.getByRole("tab", { name: /group.tool/ })).toHaveAttribute(
    "aria-selected",
    "true"
  );
});
const source = {
  conversation_id: 3,
  assistant_message_id: 8,
  reply_revision: 2,
  feedback_revision: 2,
};
const reply = {
  role: "assistant" as const,
  message: "data",
  message_id: 8,
  reply_revision: 2,
  feedback_revision: 2,
};
const noChange: TaskRow = {
  task_id: 3,
  title: "latest",
  kind: "online",
  status: "NO_IMPROVEMENT",
  display_status: "no_improvement",
  source_summary: source,
  candidate_count: 0,
  actions: [],
  stop_reason: "missing_correction",
};
it("refreshes the original workbench after a real mount, but never announces a partial write as success", async () => {
  const refresh = vi.fn().mockResolvedValue(undefined);
  const approved = {
    task_id: 5,
    candidate_id: 14,
    content_digest: "sha",
    status: "APPROVED",
    actions: ["publish"],
    approved_target: {
      kind: "workbench_mount",
      conversation_id: 81,
      expected_version: 3,
    },
    cumulative_diff: [changes[3]],
    delta: changes[3],
  };
  api.canAccessRoute.mockReturnValue(true);
  api.task.mockResolvedValue({
    ...task,
    kind: "online",
    approved_candidate_id: 14,
    source_summary: { conversation_id: 81, workbench_version: 3 },
  });
  api.candidate.mockResolvedValue(approved);
  const renderTask = () =>
    mount(
      <WorkbenchRefresh.Provider value={refresh}>
        <TaskView id={5} />
      </WorkbenchRefresh.Provider>
    );
  const publish = async () => {
    fireEvent.click(await screen.findByText("mount", {}, { timeout: 5000 }));
    await screen.findByText("publishHint");
    fireEvent.click(screen.getAllByText("mount").at(-1)!);
  };
  api.candidateAction.mockResolvedValue({
    release: { skill_id: 13, reason: "workbench_changed" },
  });
  const view = renderTask();
  await publish();
  await waitFor(() => expect(api.candidateAction).toHaveBeenCalledTimes(1));
  expect(screen.queryByText("writeSuccess")).toBeNull();
  expect(refresh).not.toHaveBeenCalled();
  view.unmount();
  api.candidateAction.mockResolvedValue({
    release: { skill_id: 14, workbench_version: 4 },
  });
  renderTask();
  await publish();
  await waitFor(() => expect(refresh).toHaveBeenCalledWith(81));
});
it("dismissed suggestions stay in history but disappear from the chat", () => {
  mount(
    <Feedback
      source={source}
      reply={reply}
      tasks={[{ ...noChange, status: "CANCELLED", stop_reason: "dismissed" }]}
    />
  );
  expect(screen.queryByText("suggestion")).toBeNull();
  expect(screen.queryByText("dismissed")).toBeNull();
});

it("shows a partial workbench release in chat with its actionable links", () => {
  api.canAccessRoute.mockReturnValue(true);
  mount(
    <Feedback
      source={source}
      reply={reply}
      tasks={[
        {
          ...noChange,
          status: "COMPLETED",
          display_status: "unbound",
          candidate_status: "APPROVED",
          source_summary: { ...source, workbench_version: 3 },
          stop_reason: undefined,
          release: { skill_id: 178, reason: "workbench_changed" },
        },
      ]}
    />
  );
  expect(screen.getByText(/#178/)).toBeVisible();
  expect(screen.getByText("workbench_changed")).toBeVisible();
  expect(screen.getByRole("link", { name: "skills" })).toHaveAttribute(
    "href",
    "/resource-space?tab=skill&view=mine"
  );
  expect(screen.getByRole("link", { name: "openWorkbench" })).toHaveAttribute(
    "href",
    "/workbench?conversation_id=" + source.conversation_id
  );
});
it("shows only the current report, rendering per-case runtime evidence as labelled fields", async () => {
  api.canAccessRoute.mockReturnValue(true);
  api.candidate.mockImplementation(async (id: number) => ({
    task_id: 5,
    candidate_id: id,
    status: "VALIDATED",
    delta: changes[id - 11],
    cumulative_diff: [
      changes[0],
      changes[2],
      ...(id === 14 ? [changes[3]] : []),
    ],
    actions: [],
    validation: {
      full: { report_evaluation_id: id + 80, total: 4, passed: 4 },
      evidence: [
        {
          case_id: 21,
          execution_id: "exec-21",
          effects: [
            {
              component: "tool_parameter_description",
              binding_id: 7,
              field_path: "inputs.amount.description",
              observed: true,
              called: true,
              values: [1234],
            },
            {
              component: "skill_content",
              binding_id: 9,
              field_path: "content",
              observed: false,
              skill_read: false,
            },
          ],
        },
      ],
    },
  }));
  mount(<TaskView id={5} />);
  expect(await screen.findByText("report #94")).toBeVisible();
  expect(screen.queryByText("report #93")).toBeNull();
  fireEvent.click(screen.getByText(/history \(/));
  fireEvent.click(screen.getAllByText("evidence").at(-1)!);
  expect(await screen.findByText(/1234/)).toBeVisible();
  expect(screen.getByText("skillNotRead")).toBeVisible();
  expect(screen.queryByText("skill_read")).toBeNull();
  expect(screen.queryByText("execution_id")).toBeNull();
});
it("hides suggestions when the active analysis has no improvement", () => {
  mount(
    <Feedback
      source={source}
      reply={reply}
      tasks={[
        {
          ...noChange,
          task_id: 4,
          title: "unrelated",
          source_summary: { ...source, reply_revision: 1 },
        },
        noChange,
        {
          ...noChange,
          task_id: 2,
          title: "history",
          stop_reason: "no_new_skill",
          source_summary: { ...source, feedback_revision: 1 },
        },
      ]}
    />
  );
  expect(screen.queryByText("suggestion")).toBeNull();
  expect(screen.queryByText("missing_correction")).toBeNull();
  expect(screen.queryByText("unrelated")).toBeNull();
  expect(screen.queryByText("history")).toBeNull();
});
it("hides a stale automatic suggestion after feedback changes", () => {
  mount(
    <Feedback
      source={source}
      reply={reply}
      tasks={[
        {
          ...noChange,
          trigger: "auto",
          status: "WAITING_CONFIRMATION",
          title: "old suggestion",
          source_summary: { ...source, feedback_revision: 1 },
        },
      ]}
    />
  );
  expect(screen.queryByText("old suggestion")).toBeNull();
});

it("saves feedback on one reply without reloading chat and uses the new revision for withdrawal", async () => {
  api.updateOpinion.mockResolvedValue(true);
  api.getById.mockResolvedValue({
    message: [{ ...reply, status: "completed", source_run_id: "run-8" }],
  });
  api.tasks.mockResolvedValue({ items: [] });
  mount(
    <EvolutionConversation id={3} enabled running={false}>
      <ReplyActions renderBar={(controls) => controls} />
    </EvolutionConversation>
  );
  await waitFor(() => expect(button("like")).toBeEnabled());
  fireEvent.click(button("like"));
  await waitFor(() =>
    expect(button("like")).toHaveAttribute("aria-pressed", "true")
  );
  fireEvent.click(button("like"));
  await waitFor(() =>
    expect(button("like")).toHaveAttribute("aria-pressed", "false")
  );
  expect(api.updateOpinion.mock.calls.map(([payload]) => payload)).toEqual([
    { message_id: 8, reply_revision: 2, feedback_revision: 2, opinion: "Y" },
    { message_id: 8, reply_revision: 2, feedback_revision: 3, opinion: null },
  ]);
  expect(api.getById).toHaveBeenCalledTimes(1);
});

it("retains an existing draft as a previous result without repeating its old suggestion", () => {
  mount(
    <Feedback
      source={source}
      reply={reply}
      tasks={[
        {
          ...noChange,
          status: "COMPLETED",
          trigger: "auto",
          candidate_status: "DRAFT",
          display_candidate_id: 14,
          title: "retained",
          suggestion: { summary: "old recommendation" },
          source_summary: { ...source, feedback_revision: 1 },
        },
      ]}
    />
  );
  expect(screen.getByText("previousCandidate")).toBeVisible();
  expect(screen.queryByText("old recommendation")).toBeNull();
  expect(button("suggestionReady")).toBeEnabled();
});

it("keeps a validated candidate accessible after a later no-op analysis", () => {
  mount(
    <Feedback
      source={source}
      reply={reply}
      tasks={[
        noChange,
        {
          ...noChange,
          task_id: 2,
          title: "approved draft",
          status: "COMPLETED",
          candidate_status: "VALIDATED",
          candidate_count: 1,
          display_candidate_id: 14,
          stop_reason: undefined,
          source_summary: { ...source, feedback_revision: 1 },
        },
      ]}
    />
  );
  expect(screen.getAllByText("previousCandidate")).toHaveLength(1);
  expect(screen.getByText("approved draft")).toBeVisible();
  expect(button("suggestionReady")).toBeEnabled();
});
it("keeps the same toolbar while sharing the pending history read and revalidates feedback after a run", async () => {
  api.canAccessRoute.mockReturnValue(true);
  const details = createConversationDetailLoader(new QueryClient(), "owner");
  const message = { ...reply, source_run_id: "run-8", status: "completed" };
  let finish!: (data: unknown) => void;
  api.getById
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        })
    )
    .mockResolvedValueOnce({ message: [{ ...message, opinion_flag: "Y" }] });
  api.tasks.mockResolvedValue({ items: [] });
  const history = details.load("3");
  function View() {
    const [running, setRunning] = useState(true);
    return (
      <ConversationDetailContext.Provider value={details}>
        <EvolutionConversation id={3} enabled running={running}>
          <ReplyActions
            renderBar={(controls, more) => (
              <div>
                <button>copy</button>
                {controls}
                <button data-conversion={!!more}>more</button>
              </div>
            )}
          />
          <button onClick={() => setRunning(false)}>finish</button>
        </EvolutionConversation>
      </ConversationDetailContext.Provider>
    );
  }
  mount(<View />);
  const copy = button("copy");
  const more = button("more");
  const like = button("like");
  expect(like).toBeDisabled();
  expect(button("dislike")).toBeDisabled();
  expect(button("feedback")).toBeDisabled();
  expect(more).toHaveAttribute("data-conversion", "false");
  finish({ message: [message] });
  await history;
  await waitFor(() => expect(like).toBeEnabled());
  expect(button("copy")).toBe(copy);
  expect(button("more")).toBe(more);
  expect(more).toHaveAttribute("data-conversion", "true");
  expect(api.getById).toHaveBeenCalledTimes(1);
  expect(api.getById).toHaveBeenCalledWith("3", { turnLimit: 20 });
  fireEvent.click(button("finish"));
  await waitFor(() => expect(like).toHaveAttribute("aria-pressed", "true"));
  expect(button("feedback")).toBeEnabled();
  expect(button("more")).toBe(more);
  expect(api.getById).toHaveBeenCalledTimes(2);
});

it("does not enable feedback or conversion for a different run", async () => {
  api.canAccessRoute.mockReturnValue(true);
  api.getById.mockResolvedValue({
    message: [{ ...reply, status: "completed", source_run_id: "old-run" }],
  });
  api.tasks.mockResolvedValue({ items: [] });
  mount(
    <EvolutionConversation id={3} enabled running={false}>
      <EvolutionSwitch />
      <ReplyActions
        renderBar={(controls, more) => (
          <>
            {controls}
            {more && "conversion"}
          </>
        )}
      />
    </EvolutionConversation>
  );
  await waitFor(() => expect(screen.getByRole("switch")).toBeEnabled());
  expect(button("like")).toBeDisabled();
  expect(button("dislike")).toBeDisabled();
  expect(screen.queryByText("conversion")).toBeNull();
  expect(api.updateOpinion).not.toHaveBeenCalled();
});

it("explains when a new chat can opt in", async () => {
  mount(
    <EvolutionConversation enabled running={false}>
      <EvolutionSwitch />
    </EvolutionConversation>
  );
  expect(screen.getByRole("switch")).toBeDisabled();
  fireEvent.mouseEnter(screen.getByText("online"));
  expect(
    await screen.findByRole("tooltip", {}, { timeout: 3000 })
  ).toHaveTextContent("createFirst");
});
it("checks once for an asynchronously archived reply after streaming finishes", async () => {
  api.getById.mockResolvedValue({ online_evolution_enabled: true });
  api.tasks.mockClear().mockResolvedValue({ items: [] });
  function Conversation() {
    const [running, setRunning] = useState(true);
    return (
      <EvolutionConversation id={3} enabled running={running}>
        <EvolutionSwitch />
        <button onClick={() => setRunning(false)}>complete</button>
      </EvolutionConversation>
    );
  }
  mount(<Conversation />);
  await waitFor(() => expect(screen.getByRole("switch")).toBeChecked());
  fireEvent.click(button("complete"));
  await waitFor(() => expect(api.tasks).toHaveBeenCalledTimes(3), {
    timeout: 4600,
  });
});
it("offers published evaluators and excludes disabled versions but retains archived versions", async () => {
  api.sets.mockResolvedValue([]);
  api.agents.mockResolvedValue([{ agent_id: 4, name: "agent" }]);
  api.versions.mockResolvedValue([
    { version_no: 2, status: "DISABLED" },
    { version_no: 3, status: "RELEASED" },
    { version_no: 1, status: "ARCHIVED" },
  ]);
  api.evaluators.mockResolvedValue([
    { evaluator_id: 4, name: "Draft score", status: "DRAFT" },
    { evaluator_id: 5, name: "Active score", status: "PUBLISHED" },
  ]);
  mount(
    <>
      <AgentInputs value={{ agent_id: 4 }} change={vi.fn()} />
      <EvaluationInputs value={{}} change={vi.fn()} />
    </>
  );
  expect(screen.queryByText("roleHint")).toBeNull();
  fireEvent.mouseDown(screen.getByRole("combobox", { name: "version" }));
  await screen.findAllByText("v3");
  expect(screen.queryAllByText("v1").length).toBeGreaterThan(0);
  expect(screen.queryByText("v2")).toBeNull();
  fireEvent.mouseDown(screen.getByRole("combobox", { name: "evaluators" }));
  await screen.findAllByText("Active score");
  expect(screen.queryByText("Draft score")).toBeNull();
});

it("keeps an unsubmitted comment after an error and submits the durable message and revision only once", async () => {
  api.updateOpinion.mockRejectedValue(new Error("failed"));
  mount(
    <Feedback
      source={{
        conversation_id: 3,
        assistant_message_id: 8,
        reply_revision: 2,
        feedback_revision: 1,
      }}
      reply={{
        message: "same",
        role: "assistant",
        message_id: 8,
        reply_revision: 2,
        opinion_flag: "N",
        comment: "previous",
      }}
      tasks={[]}
    />
  );
  fireEvent.click(button("feedback"));
  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "wrong currency" },
  });
  fireEvent.click(button("save"));
  await waitFor(() => expect(api.updateOpinion).toHaveBeenCalledTimes(1));
  expect(api.updateOpinion.mock.calls[0][0]).toEqual({
    message_id: 8,
    reply_revision: 2,
    opinion: "N",
    comment: "wrong currency",
  });
  expect(screen.getByRole("textbox")).toHaveValue("wrong currency");
});

it("keeps task title links and offers one permission-aware next step", async () => {
  api.canAccessRoute.mockReturnValue(true);
  api.agents.mockResolvedValue([]);
  api.tasks.mockResolvedValue({
    total: 3,
    items: [
      { ...noChange, task_id: 8, candidate_count: 0, title: "Empty" },
      {
        ...noChange,
        task_id: 9,
        candidate_count: 1,
        display_candidate_id: 14,
        status: "COMPLETED",
        display_status: "pending_review",
        title: "Review",
        candidate_actions: ["approve"],
      },
      {
        ...noChange,
        task_id: 10,
        candidate_count: 0,
        status: "WAITING_CONFIRMATION",
        display_status: "waiting_confirmation",
        title: "Suggestion",
        actions: ["draft", "dismiss"],
      },
    ],
  });
  mount(<EvolutionPage />);
  fireEvent.click(button("pickTraceCases"));
  expect(api.push).toHaveBeenCalledWith("/observability?replies=1");
  expect(
    await screen.findByRole("link", { name: "goReview" }, { timeout: 6000 })
  ).toHaveAttribute("href", expect.stringContaining("/evolution/9"));
  expect(screen.getByRole("link", { name: "viewSuggestion" })).toBeVisible();
  const links = screen.getAllByRole("link", {
    name: /^(Empty|Review|Suggestion)$/,
  });
  expect(links.map((link) => link.getAttribute("href")?.split("?")[0])).toEqual(
    ["/evolution/8", "/evolution/9", "/evolution/10"]
  );
  expect(
    screen.queryByRole("button", { name: /^(artifacts|toDraft|dismiss)$/ })
  ).toBeNull();
});

it("switches the optimization focus without losing the other evaluator", async () => {
  api.evaluators.mockResolvedValue([
    { evaluator_id: 1, name: "Answers", status: "PUBLISHED" },
    { evaluator_id: 2, name: "Tools", status: "PUBLISHED" },
  ]);
  const change = vi.fn();
  mount(
    <EvaluationInputs
      value={{ primary_evaluator_id: 1, required_evaluator_ids: [2] }}
      change={change}
    />
  );
  fireEvent.click(
    await screen.findByRole("radio", { name: "Tools" }, { timeout: 6000 })
  );
  expect(change).toHaveBeenCalledWith({
    primary_evaluator_id: 2,
    required_evaluator_ids: [1],
  });
});

function Investigation() {
  const { select } = useDiagnosis();
  return (
    <>
      <button
        onClick={() =>
          select([{ agent_evaluation_id: 2, agent_evaluation_case_id: 5 }])
        }
      >
        passed case
      </button>
      <Diagnosis />
    </>
  );
}

it.each([true, false])(
  "only offers accessible sources before selection (observability: %s)",
  (observe) => {
    api.canAccessRoute.mockImplementation(
      (path) => path !== "/observability" || observe
    );
    mount(
      <DiagnosisProvider scope="owner">
        <Investigation />
      </DiagnosisProvider>
    );
    expect(screen.queryByText("diagnosis.start")).toBeNull();
    expect(screen.queryByText("returnList")).toBeNull();
    expect(
      screen.getByRole("link", { name: "diagnosis.chooseReport" })
    ).toHaveAttribute("href", "/evaluation?tab=runs");
    const traces = screen.queryByRole("link", {
      name: "diagnosis.chooseTraces",
    });
    if (observe) expect(traces).toHaveAttribute("href", "/observability");
    else expect(traces).toBeNull();
    fireEvent.click(screen.getByText("passed case"));
    expect(screen.queryByText("diagnosis.chooseReport")).toBeNull();
    expect(screen.queryByText("diagnosis.chooseTraces")).toBeNull();
    expect(screen.queryByText("returnList")).toBeNull();
    expect(button("diagnosis.start")).toBeEnabled();
  }
);

it("lets readers change reports before submission returns without cancelling it or losing selection", async () => {
  api.canAccessRoute.mockReturnValue(true);
  const saved = savedReport();
  const older = {
    history_id: 3,
    title: "Older",
    summary: { cases: 4, findings: 4 },
  };
  api.diagnosisHistory.mockResolvedValue({ total: 1, items: [older] });
  api.diagnosisDetail.mockResolvedValue(saved);
  let submitted!: (value: unknown) => void;
  api.analyze.mockReturnValueOnce(
    new Promise((resolve) => {
      submitted = resolve;
    })
  );
  mount(
    <DiagnosisProvider scope="owner">
      <Investigation />
    </DiagnosisProvider>
  );
  await screen.findByLabelText("boxes");
  fireEvent.click(screen.getByText("passed case"));
  fireEvent.click(button("diagnosis.start"));
  const request = api.analyze.mock.calls[0][1];
  const oldButton = screen.getByRole("button", { name: /Older/ });
  expect(oldButton).toBeEnabled();
  fireEvent.click(oldButton);
  fireEvent.click(await screen.findByLabelText("boxes"));
  expect(request.aborted).toBe(false);
  api.diagnosisHistory.mockResolvedValue({
    total: 2,
    items: [
      {
        history_id: 4,
        job_status: "queued",
        title: "Newest",
        summary: { cases: 1 },
      },
      older,
    ],
  });
  submitted({ history_id: 4, job_status: "queued" });
  await screen.findByText("Newest");
  expect(screen.getByLabelText("boxes")).toBeChecked();
  expect(oldButton).toHaveAttribute("aria-current", "true");
  expect(api.analyze).toHaveBeenCalledTimes(1);
});

it("restores pending history on mount and loads its result without another submission", async () => {
  api.canAccessRoute.mockReturnValue(true);
  const saved = savedReport();
  api.diagnosisHistory.mockResolvedValue({
    total: 1,
    items: [{ history_id: 3, job_status: "running", summary: { cases: 4 } }],
  });
  let finish!: (value: unknown) => void;
  api.diagnosisDetail
    .mockResolvedValueOnce({
      ...saved,
      report: { history_id: 3, job_status: "running", processed: 0, items: [] },
    })
    .mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      })
    );
  mount(
    <DiagnosisProvider scope="owner">
      <Investigation />
    </DiagnosisProvider>
  );
  expect(await screen.findByText("diagnosis.inBackground")).toBeVisible();
  expect(screen.queryByText("diagnosis.conclusion")).toBeNull();
  expect(screen.queryByText("traceStart")).toBeNull();
  finish(saved);
  expect(await screen.findByLabelText("boxes")).toBeEnabled();
  expect(api.analyze).not.toHaveBeenCalled();
});

it("returns to the last viewed report when cancelling new sources and retries only failures", async () => {
  const saved = savedReport();
  const source = saved.request.sources[0];
  api.diagnosisDetail.mockResolvedValue({
    ...saved,
    report: {
      ...saved.report,
      items: [
        {
          ...saved.report.items[0],
          status: "failed",
          source,
          findings: [],
          missing: ["analysis_failed"],
        },
      ],
      groups: [],
    },
  });
  api.diagnosisHistory.mockResolvedValue({
    items: [{ history_id: 3, title: "Fees", summary: { failed: 1 } }],
    total: 1,
  });
  mount(
    <DiagnosisProvider scope="owner">
      <Investigation />
    </DiagnosisProvider>
  );
  await screen.findByText("diagnosis.again");
  fireEvent.click(screen.getByText("passed case"));
  fireEvent.click(button("cancel"));
  await screen.findByText("diagnosis.again");
  expect(api.diagnosisDetail).toHaveBeenCalledTimes(2);
  expect(api.analyze).not.toHaveBeenCalled();
  fireEvent.click(button("diagnosis.again"));
  expect(screen.queryByText("diagnosis.analysis_failed")).toBeNull();
  api.analyze.mockResolvedValue(saved.report);
  fireEvent.click(button("diagnosis.start"));
  await waitFor(() =>
    expect(api.analyze).toHaveBeenCalledWith(
      expect.objectContaining({ sources: [source] }),
      expect.any(AbortSignal)
    )
  );
});

it("keeps diagnosis separate from task creation and clears private results on identity change", async () => {
  api.canAccessRoute.mockReturnValue(false);
  api.analyze.mockResolvedValue({
    items: [
      {
        status: "insufficient_evidence",
        source: { agent_evaluation_id: 2, agent_evaluation_case_id: 5 },
        findings: [],
        missing: ["evaluation_material"],
      },
    ],
    groups: [],
    counts: { cases: 1, failed: 0, insufficient_evidence: 1 },
  });
  function Session() {
    const [scope, setScope] = useState("owner");
    return (
      <DiagnosisProvider scope={scope}>
        <button onClick={() => setScope("new")}>switch tenant</button>
        <Investigation />
      </DiagnosisProvider>
    );
  }
  mount(<Session />);
  fireEvent.click(screen.getByText("passed case"));
  expect(api.analyze).not.toHaveBeenCalled();
  fireEvent.click(button("diagnosis.start"));
  expect(await screen.findByText("diagnosis.needsConfirmation")).toBeVisible();
  expect(screen.getByText("diagnosis.evaluation_material")).not.toBeVisible();
  fireEvent.click(screen.getByText("diagnosis.evidence"));
  expect(screen.getByText("diagnosis.evaluation_material")).toBeVisible();
  expect(screen.queryByText("diagnosis.again")).toBeNull();
  expect(screen.queryByText("diagnosis.close")).toBeNull();
  expect(screen.queryByText("diagnosis.more")).toBeNull();
  expect(api.analyze).toHaveBeenCalledTimes(1);
  expect(api.start).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("switch tenant"));
  expect(screen.queryByText("diagnosis.evaluation_material")).toBeNull();
  expect(screen.queryByText("diagnosis.start")).toBeNull();
});

function savedReport() {
  const sources = [1, 2, 3, 4].map((id) => ({
    agent_evaluation_id: 5,
    agent_evaluation_case_id: id,
  }));
  return {
    request: { sources, objective: "", mode: "auto" },
    report: {
      history_id: 3,
      title: "Fees",
      counts: { cases: 4 },
      method: "jiuwen_rsi" as const,
      groups: [],
      evaluation: {
        agent_evaluation_id: 5,
        evaluation_set_id: null,
        agent_id: 6,
        agent_version_no: 1,
        status: "COMPLETED",
        evaluator_config: { no_set_mode: true, evaluator_ids: [] },
      },
      items: sources.map((source, i) => ({
        source,
        status: "findings" as const,
        segments: [],
        missing: [],
        question: "Delivery fee " + (i + 1),
        answer: JSON.stringify({ answer: "30" }),
        reference: "50",
        findings: [
          {
            id: String(i),
            agent_id: 6,
            agent_version_no: i === 3 ? 2 : 1,
            phenomenon: ["boxes", "boxes", "logs", "size"][i],
            cause: "member_harness",
            expected: "",
            impact: "high",
            alternative: "",
            verification: "Count boxes",
            missing: [],
            evidence: [source],
            counterevidence: [],
            blocked: i === 2 ? ("manual" as const) : undefined,
          },
        ],
      })),
    },
  };
}

it("uses a private draft for unlinked cases, without putting reference labels into the objective", () => {
  const { report, request } = savedReport();
  const seed = selectedSeed(report, ["0", "1"], "Fees", "");
  expect(formRequest(seed)).toMatchObject({
    agent_id: 6,
    agent_version_no: 1,
    diagnosis: { history_id: 3, finding_ids: ["0", "1"] },
    trace_sources: request.sources.slice(0, 2),
    objective: "Count boxes",
  });
  expect(seed).not.toHaveProperty("source_evaluation_id");
  expect(formRequest({ ...seed, diagnosis: undefined })).toBeNull();
  expect(readable(report.items[0].answer)).toBe("30");
});

it("keeps diagnosis filters active while collapsed and resets the search and filters together", async () => {
  api.canAccessRoute.mockReturnValue(true);
  mount(
    <DiagnosisProvider scope="owner">
      <Diagnosis />
    </DiagnosisProvider>
  );
  const toggle = await screen.findByRole("button", {
    name: "diagnosis.advancedFilters",
  });
  const search = screen.getByLabelText("diagnosis.search");
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByLabelText("diagnosis.agentFilter")).toBeNull();
  expect(screen.queryByText("diagnosis.reset")).toBeNull();
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  fireEvent.change(screen.getByLabelText("diagnosis.agentFilter"), {
    target: { value: "Gate" },
  });
  fireEvent.click(toggle);
  fireEvent.change(search, { target: { value: "fee" } });
  await waitFor(() =>
    expect(api.diagnosisHistory).toHaveBeenLastCalledWith(
      1,
      expect.anything(),
      { agent: "Gate", keyword: "fee" }
    )
  );
  expect(toggle).toHaveTextContent("(1)");
  expect(screen.queryByLabelText("diagnosis.agentFilter")).toBeNull();
  fireEvent.click(toggle);
  expect(screen.getByLabelText("diagnosis.agentFilter")).toHaveValue("Gate");
  fireEvent.click(button("diagnosis.reset"));
  expect(search).toHaveValue("");
  expect(screen.getByLabelText("diagnosis.agentFilter")).toHaveValue("");
  expect(toggle).not.toHaveTextContent("(1)");
  await waitFor(() =>
    expect(api.diagnosisHistory).toHaveBeenLastCalledWith(
      1,
      expect.anything(),
      {}
    )
  );
});

it("shows one latest task per problem and keeps earlier tasks accessible without repeating links", async () => {
  api.canAccessRoute.mockReturnValue(true);
  const report = {
    ...savedReport().report,
    tasks: {
      "0": [{ task_id: 10, status: "FAILED" }],
      "1": [
        { task_id: 12, status: "PUBLISHED", published_version: 2 },
        { task_id: 10, status: "FAILED" },
      ],
      "3": [{ task_id: 11, status: "RUNNING" }],
    },
  };
  mount(
    <DiagnosisProvider scope="owner">
      <DiagnosisResults
        report={report}
        selected={[]}
        onSelect={vi.fn()}
        onLocate={vi.fn()}
        onLaunch={vi.fn()}
      />
    </DiagnosisProvider>
  );
  expect(screen.queryByText("diagnosis.details")).toBeNull();
  expect(screen.queryByText("diagnosis.explain")).toBeNull();
  expect(screen.getAllByText(/diagnosis.viewTask/)).toHaveLength(2);
  expect(
    screen.getByText(/diagnosis.task.PUBLISHED v2/).closest("a")
  ).toHaveAttribute("href", "/evolution/12");
  expect(screen.queryByText(/diagnosis.task.FAILED/)).toBeNull();
  fireEvent.click(screen.getByLabelText("diagnosis.earlierTasks"));
  expect(
    (await screen.findByText(/diagnosis.task.FAILED/)).closest("a")
  ).toHaveAttribute("href", "/evolution/10");
});

it("distinguishes reference, explicit user answer, inferred output and unknown expectations", () => {
  const item = savedReport().report.items[0];
  const finding = {
    ...item.findings[0],
    expected: "冷链 5 箱×10 元=50，仅输出整数 50；普通配送 3 箱=30。",
  };
  expect(expectation(item, finding)).toEqual({
    label: "referenceAnswer",
    answer: "50",
  });
  expect(expectation({ ...item, reference: "" }, finding).label).toBe(
    "noExpectation"
  );
  const trace = {
    ...item,
    source: { conversation_id: 1, trajectory_id: "abc" },
    reference: undefined,
  };
  expect(expectation(trace, finding)).toEqual({
    label: "aiExpectation",
    answer: "50",
  });
  expect(expectation({ ...trace, user_expectation: "0" }, finding)).toEqual({
    label: "userExpectation",
    answer: "0",
  });
  expect(expectation(trace, { ...finding, expected: "" }).label).toBe(
    "noExpectation"
  );
  const ambiguous = "仅输出整数 3；仅输出整数 5";
  expect(expectation(trace, { ...finding, expected: ambiguous }).answer).toBe(
    ambiguous
  );
});

it("keeps evidence gaps and duplicate feedback out of the main result", async () => {
  const saved = savedReport();
  const source = { conversation_id: 1, trajectory_id: "trace" };
  const finding = {
    ...saved.report.items[0].findings[0],
    cause: "Missed insulated box",
    expected: "仅输出整数 50",
    alternative: "Check data",
    missing: ["E3 missing"],
  };
  api.diagnosisHistory.mockResolvedValue({
    total: 1,
    items: [{ history_id: 25, summary: { executions: 1 } }],
  });
  api.diagnosisDetail.mockResolvedValue({
    request: { sources: [source], objective: "Use cold chain rules" },
    report: {
      history_id: 25,
      title: "x".repeat(60),
      counts: { executions: 1 },
      items: [
        {
          source,
          status: "findings",
          feedback: "Use cold chain rules",
          answer: "30",
          missing: ["E2 missing"],
          findings: [finding],
        },
      ],
    },
  });
  mount(
    <DiagnosisProvider scope="owner">
      <Diagnosis />
    </DiagnosisProvider>
  );
  expect(await screen.findByText("diagnosis.aiExpectation")).toBeVisible();
  expect(screen.getByText("diagnosis.reportTitle #25")).toBeVisible();
  expect(screen.getByText("50")).toBeVisible();
  for (const message of ["E2 missing", "E3 missing"])
    expect(screen.getByText(message)).not.toBeVisible();
  fireEvent.click(screen.getByText("diagnosis.evidence"));
  expect(screen.getByText("diagnosis.feedbackAndGoal")).toBeVisible();
  expect(screen.getAllByText(/Use cold chain rules/)).toHaveLength(1);
  for (const message of ["E2 missing", "E3 missing"])
    expect(screen.getByText(message)).toBeVisible();
});

it("opens recent history, keeps page and scroll, groups duplicate problems and separates versions", async () => {
  api.canAccessRoute.mockReturnValue(true);
  api.diagnosisHistory.mockImplementation(async (page: number) => ({
    total: 25,
    items: [
      {
        history_id: page,
        title: "Batch " + page,
        create_time: "2026-12-18T02:54:33Z",
        summary: { cases: 4, findings: 4 },
      },
    ],
  }));
  api.diagnosisDetail.mockImplementation(async () => savedReport());
  mount(
    <DiagnosisProvider scope="owner">
      <Diagnosis />
    </DiagnosisProvider>
  );
  expect(await screen.findByLabelText("boxes")).toBeEnabled();
  expect(screen.getByLabelText("logs")).toBeDisabled();
  expect(screen.getByText("traceStart").closest("button")).toBeDisabled();
  expect(screen.queryByText("member_harness")).toBeNull();
  fireEvent.click(screen.getByLabelText("boxes"));
  expect(screen.getByLabelText("size")).toBeDisabled();
  expect(screen.getByText("diagnosis.affected 2")).toBeVisible();
  expect(screen.queryByText(/diagnosis.sources/)).toBeNull();
  expect(screen.getAllByText("diagnosis.actual")).toHaveLength(4);
  expect(screen.getAllByText("diagnosis.referenceAnswer")).toHaveLength(4);
  expect(screen.getAllByText("diagnosis.cause")).toHaveLength(3);
  for (const index of [2, 4]) {
    expect(screen.getByText("Delivery fee " + index)).toBeVisible();
    const link = screen.getAllByText(/diagnosis.originalRecord ·/)[index - 1];
    fireEvent.click(link.closest("details")!.querySelector("summary")!);
    fireEvent.click(link);
    const drawer = await screen.findByRole("dialog");
    expect(
      await within(drawer).findByText("Look up delivery fee")
    ).toBeVisible();
    expect(api.diagnosisCase).toHaveBeenLastCalledWith(
      5,
      index,
      expect.anything()
    );
    fireEvent.click(within(drawer).getByRole("button", { name: /close/i }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByLabelText("boxes")).toBeChecked();
  }
  expect(screen.getByText("traceStart").closest("button")).toBeEnabled();
  fireEvent.click(screen.getByText("clear"));
  expect(screen.getByLabelText("size")).toBeEnabled();
  fireEvent.click(within(screen.getByTitle("3")).getByRole("button"));
  const row = (await screen.findByText("Batch 3")).closest("button")!;
  const list = row.parentElement!.parentElement!;
  list.scrollTop = 65;
  fireEvent.click(row);
  await waitFor(() =>
    expect(api.diagnosisDetail).toHaveBeenLastCalledWith(3, expect.anything())
  );
  expect(await screen.findByLabelText("boxes")).not.toBeChecked();
  expect(list.scrollTop).toBe(65);
  expect(row).toHaveAttribute("aria-current", "true");
  expect(api.diagnosisHistory.mock.calls.map(([page]) => page)).toEqual([1, 3]);
  expect(api.analyze).not.toHaveBeenCalled();
}, 15000);

it("disables problem selection and explains read-only access", async () => {
  api.diagnosisHistory.mockResolvedValue({
    total: 1,
    items: [{ history_id: 3, summary: { cases: 4 } }],
  });
  api.diagnosisDetail.mockResolvedValue(savedReport());
  mount(
    <DiagnosisProvider scope="owner">
      <Diagnosis />
    </DiagnosisProvider>
  );
  expect(await screen.findByText("diagnosis.readOnly")).toBeVisible();
  expect(checkbox("boxes")).toBeDisabled();
  expect(button("traceStart")).toBeDisabled();
});

it("opens a read-only diagnosis with mixed sources without starting analysis or importing", async () => {
  api.canAccessRoute.mockImplementation((path) => path !== "/evolution");
  const sources = [
    traceSources[0],
    { conversation_id: 3, trajectory_id: "segment" },
  ];
  function State() {
    return <output>{JSON.stringify(useDiagnosis().sources)}</output>;
  }
  mount(
    <DiagnosisProvider scope="tenant/owner">
      <TraceActions sources={sources} />
      <State />
    </DiagnosisProvider>
  );
  fireEvent.click(button("diagnosis.title"));
  expect(api.push).toHaveBeenCalledWith("/evaluation?tab=diagnosis");
  expect(screen.getByRole("status")).toHaveTextContent(JSON.stringify(sources));
  expect(api.analyze).not.toHaveBeenCalled();
  expect(api.traceImport).not.toHaveBeenCalled();
  expect(api.tracePreview).not.toHaveBeenCalled();
  expect(api.start).not.toHaveBeenCalled();
});

it("keeps the actual problem and asks before adding unrelated set cases as controls", async () => {
  api.canAccessRoute.mockReturnValue(true);
  const source = traceSources[0];
  api.tracePreview.mockResolvedValue({
    drafts: [
      {
        source,
        inputs: { query: "cold" },
        label: { answer: "" },
        answer: "30",
      },
    ],
    missing: [],
  });
  api.sets.mockResolvedValue([{ evaluation_set_id: 50, name: "archives" }]);
  api.evaluators.mockResolvedValue([
    { evaluator_id: 7, name: "quality", status: "PUBLISHED" },
  ]);
  api.cases.mockResolvedValue([
    {
      evaluation_set_case_id: 151,
      inputs: { query: "archive" },
      label: { answer: "A" },
    },
  ]);
  function Review() {
    const { view, ready, material } = useValidationSettings(
      true,
      {
        trace_sources: [source],
        evaluation_set_id: 50,
        primary_evaluator_id: 7,
      },
      vi.fn()
    );
    return (
      <>
        {view}
        <output>{ready ? JSON.stringify(material) : "blocked"}</output>
      </>
    );
  }
  mount(<Review />);
  fireEvent.change(await screen.findByRole("textbox", { name: "expected" }), {
    target: { value: "50" },
  });
  expect(await screen.findByText("noCoverage")).toBeVisible();
  expect(screen.getByText("blocked")).toBeVisible();
  fireEvent.click(button("includeSource"));
  const result = JSON.parse(screen.getByRole("status").textContent!);
  expect(result.cases).toMatchObject([
    {
      source,
      is_target: true,
      inputs: { query: "cold" },
      label: { answer: "50" },
    },
    {
      is_target: false,
      set_ref: { evaluation_set_id: 50, evaluation_set_case_id: 151 },
    },
  ]);
  expect(api.traceImport).not.toHaveBeenCalled();
});

it("passes reviewed trace material and a distinct control to the current candidate only", async () => {
  api.canAccessRoute.mockReturnValue(true);
  const source = traceSources[0];
  api.task.mockResolvedValue({
    ...task,
    source_summary: { origin: "trace" },
    trace_sources: [source],
    validation_input: { primary_evaluator_id: 7, evaluation_set_id: 34 },
  });
  api.sets.mockResolvedValue([{ evaluation_set_id: 34, name: "fees" }]);
  api.cases.mockResolvedValue([
    {
      evaluation_set_case_id: 8,
      inputs: { query: "distinct" },
      label: { answer: "other answer" },
    },
  ]);
  api.evaluators.mockResolvedValue([
    { evaluator_id: 7, name: "quality", status: "PUBLISHED" },
  ]);
  api.candidate.mockResolvedValue({
    task_id: 5,
    candidate_id: 14,
    status: "DRAFT",
    content_digest: "sha",
    delta: changes[0],
    cumulative_diff: [changes[0]],
    actions: ["validate"],
  });
  api.tracePreview.mockResolvedValueOnce({
    drafts: [
      {
        source,
        inputs: {
          query: "repeat",
          context: "prefix",
          attachment_refs: ["s3://allowed/a"],
        },
        label: { answer: "" },
        answer: "prior answer",
      },
    ],
    missing: [],
  });
  mount(<TaskView id={5} />);
  fireEvent.click(await screen.findByText("validate", {}, { timeout: 5000 }));
  const dialog = within(
    (await screen.findByText("validateHint")).closest<HTMLElement>(
      '[role="dialog"]'
    )!
  );
  expect(dialog.queryByRole("radio", { name: "privateCases" })).toBeNull();
  const field = await screen.findByRole("textbox", { name: "expected" });
  const submit = dialog.getByRole("button", { name: "validate" });
  expect(submit).toBeDisabled();
  fireEvent.change(field, { target: { value: "approved answer" } });
  expect(api.traceImport).not.toHaveBeenCalled();
  expect(api.candidateAction).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole("button", { name: "includeSource" }));
  await waitFor(() => expect(submit).toBeEnabled());
  fireEvent.click(submit);
  await waitFor(() => expect(api.candidateAction).toHaveBeenCalledOnce());
  const [candidate, operation, payload] = api.candidateAction.mock.calls[0];
  expect(candidate.candidate_id).toBe(14);
  expect(operation).toBe("validate");
  expect(payload.cases).toMatchObject([
    {
      source,
      is_target: true,
      inputs: {
        query: "repeat",
        context: "prefix",
        attachment_refs: ["s3://allowed/a"],
      },
      label: { answer: "approved answer" },
    },
    { is_target: false, inputs: { query: "distinct" } },
  ]);
  expect(JSON.stringify(payload)).not.toContain("prior answer");
  expect(payload).not.toHaveProperty("evaluation_set_id");
});

it("shows the exact baseline exchange once for legacy English diagnostics", async () => {
  api.reportAnswers.mockResolvedValue(
    new Map([
      [
        131,
        { question: "分币种汇总", answer: "USD=15", expected: "USD=10,EUR=5" },
      ],
    ])
  );
  api.locale = "zh";
  api.canAccessRoute.mockReturnValue(true);
  api.task.mockResolvedValue({
    ...task,
    attempts: attempts.map((a) => ({
      ...a,
      target_ids: [131],
      diagnosis_category: "instruction",
      diagnosis: "The invoice rule mixes currencies.",
      recommended_action: "Group the invoice amounts.",
      rationale: "The old skill is responsible.",
      expected_behavior: "Separate currencies.",
    })),
  });
  const delta = {
    ...changes[3],
    before: "按首个币种累加",
    after: "按币种分别汇总",
  };
  api.candidate.mockResolvedValue({
    task_id: 5,
    candidate_id: 14,
    delta,
    validation: { baseline: { report_evaluation_id: 283 } },
    cumulative_diff: [delta],
    actions: [],
  });
  mount(<TaskView id={5} />);
  expect(await screen.findByText("分币种汇总")).toBeVisible();
  expect(api.reportAnswers).toHaveBeenCalledWith(
    283,
    expect.any(AbortSignal),
    131
  );
  expect(screen.getByText("USD=15")).toBeVisible();
  expect(screen.getByText("USD=10,EUR=5")).toBeVisible();
  expect(screen.queryByText("previousRule")).toBeNull();
  expect(screen.queryByText("artifacts")).toBeNull();
  expect(screen.queryByText("viewArtifact")).toBeNull();
  expect(
    screen.queryByText(
      /Group the invoice amounts|The old skill|Separate currencies|destination/
    )
  ).toBeNull();
  expect(
    screen.getByText("content").closest("[aria-expanded]")
  ).toHaveAttribute("aria-expanded", "true");
  expect(await screen.findByText("before")).toBeVisible();
  expect(screen.getByText("after").parentElement).toHaveTextContent(
    "按币种分别汇总"
  );
  expect(
    screen.queryByText(
      /The invoice rule mixes currencies|instruction|viewOriginalExplanation/
    )
  ).toBeNull();
});

it.each(["restricted", "multiple", "unavailable", "missing", "localized"])(
  "keeps the original diagnosis when %s",
  async (mode) => {
    api.locale = "zh";
    api.canAccessRoute.mockReturnValue(mode !== "restricted");
    const diagnosis =
      mode === "localized" ? "旧运费规则错误" : "The shipping rule is wrong.";
    api.task.mockResolvedValue({
      ...task,
      candidate_actions: ["approve"],
      attempts: [
        {
          ...attempts[3],
          diagnosis,
          target_ids: mode === "multiple" ? [12, 13] : [12],
        },
      ],
    });
    api.candidate.mockResolvedValue({
      candidate_id: 14,
      task_id: 5,
      delta: changes[0],
      cumulative_diff: [changes[0]],
      validation: { baseline: { report_evaluation_id: 8 } },
    });
    if (mode === "unavailable")
      api.reportAnswers.mockRejectedValue(new Error("unavailable"));
    else
      api.reportAnswers.mockResolvedValue(
        new Map([[13, { question: "unrelated", answer: "wrong" }]])
      );
    mount(<TaskView id={5} />);
    await screen.findByText("before");
    if (mode === "missing" || mode === "unavailable")
      await waitFor(() => expect(api.reportAnswers).toHaveBeenCalledTimes(1));
    else expect(api.reportAnswers).not.toHaveBeenCalled();
    expect(await screen.findByText(diagnosis)).toBeVisible();
    expect(screen.queryByText("unrelated")).toBeNull();
    expect(screen.queryByText("artifacts")).toBeNull();
    expect(screen.queryByRole("button", { name: "goReview" })).toBeNull();
    expect(screen.queryByRole("button", { name: "approve" })).toBeNull();
  }
);

it("identifies the interrupted case and preserves the retry and report actions", async () => {
  api.canAccessRoute.mockReturnValue(true);
  api.task.mockResolvedValue({
    ...task,
    status: "FAILED",
    display_status: "failed",
    stop_reason: "root_answer_missing",
    selected_candidate_id: null,
    candidate_count: 0,
    actions: ["retry"],
    attempts: [
      {
        attempt_id: 1,
        attempt_no: 0,
        phase: "BASELINE",
        result: "INCONCLUSIVE",
        report_evaluation_id: 396,
        failure: {
          step: "receipt",
          case_id: 79,
          question: "cold shipment",
          completed: 1,
          total: 4,
        },
      },
    ],
  });
  mount(<TaskView id={5} />);
  expect(await screen.findByText("cold shipment")).toBeVisible();
  expect(screen.getByText("failedCase #79")).toBeVisible();
  expect(screen.getByText("checkAnswer")).toBeVisible();
  expect(screen.getByText("report #396")).toHaveAttribute(
    "href",
    "/evaluation/396"
  );
  expect(button("retry")).toBeEnabled();
  expect(button("adjustAndRestart")).toBeEnabled();
});

it("reuses only an exact match, and never silently replaces a conflicting answer", async () => {
  api.canAccessRoute.mockReturnValue(true);
  const source = traceSources[0];
  api.tracePreview.mockResolvedValue({
    drafts: [{ source, inputs: { query: "cold" }, answer: "30" }],
    missing: [],
  });
  api.sets.mockResolvedValue([{ evaluation_set_id: 34, name: "fees" }]);
  api.evaluators.mockResolvedValue([
    { evaluator_id: 7, name: "quality", status: "PUBLISHED" },
  ]);
  api.cases.mockResolvedValue([
    {
      evaluation_set_case_id: 79,
      inputs: { query: "cold" },
      label: { answer: "50" },
    },
    {
      evaluation_set_case_id: 80,
      inputs: { query: "normal" },
      label: { answer: "30" },
    },
  ]);
  function Review() {
    const { view, ready, material } = useValidationSettings(
      true,
      {
        trace_sources: [source],
        evaluation_set_id: 34,
        primary_evaluator_id: 7,
      },
      vi.fn()
    );
    return (
      <>
        {view}
        <output>{ready ? JSON.stringify(material) : "blocked"}</output>
      </>
    );
  }
  mount(<Review />);
  const answer = await screen.findByRole("textbox", { name: "expected" });
  fireEvent.change(answer, { target: { value: "60" } });
  expect(await screen.findByText("answerConflict")).toBeVisible();
  expect(screen.getByText("blocked")).toBeVisible();
  fireEvent.change(answer, { target: { value: "50" } });
  expect(JSON.parse(screen.getByRole("status").textContent!)).toMatchObject({
    evaluation_set_id: 34,
    target_case_ids: [79],
    matched_cases: [{ source, label: { answer: "50" } }],
  });
});
