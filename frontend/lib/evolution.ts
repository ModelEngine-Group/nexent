// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { SCOPE_GROUPS, VALIDATION_GROUPS } from "@/const/evolution";
import type { ApiMessage } from "@/types/conversation";
import type {
  Change,
  ComponentId,
  EvolutionScope,
  ReportInput,
  TaskRow,
  TraceSource,
  TaskTraceReview,
  PrivateCase,
  StartValues,
  TraceDraft,
  CaseGroups,
  StageSummary,
  Target,
  Release,
} from "@/types/evolution";

export const groupComponents = (group: keyof typeof SCOPE_GROUPS) =>
  SCOPE_GROUPS[group];
export function componentScope(
  mode: "auto" | "custom",
  components: ComponentId[]
): EvolutionScope | null {
  if (mode === "auto") return { scope_mode: "auto" };
  return components.length
    ? { scope_mode: "custom", components: [...new Set(components)] }
    : null;
}
export function compareReportCase(
  stage: StageSummary,
  id: number,
  evidence?: { case_id: number; status: string },
  baselineCaseIds?: number[]
) {
  if (!evidence || evidence.case_id !== id) return "missingData";
  if (evidence.status === "INVALID") return "invalidScore";
  if (evidence.status !== "VALID") return "inconclusive";
  if (
    (baselineCaseIds && !baselineCaseIds.includes(id)) ||
    !stage.regressions ||
    !stage.improvements
  )
    return "notComparable";
  if (stage.regressions.includes(id)) return "regressions";
  if (stage.improvements.includes(id)) return "improvements";
  return "unchanged";
}

export function reportSeed(
  run: ReportInput,
  rows: { agent_evaluation_case_id: number; evaluation_set_case_id: number }[]
): StartValues | undefined {
  if (
    run.status?.toUpperCase() !== "COMPLETED" ||
    run.evaluator_config?.no_set_mode ||
    !run.evaluation_set_id ||
    !run.agent_id ||
    !(run.agent_version_no > 0) ||
    rows.some((x) => !x.evaluation_set_case_id)
  )
    return;
  const evaluators = [...new Set(run.evaluator_config?.evaluator_ids || [])];
  return {
    source_evaluation_id: run.agent_evaluation_id,
    evaluation_set_id: run.evaluation_set_id,
    agent_id: run.agent_id,
    agent_version_no: run.agent_version_no,
    primary_evaluator_id: evaluators[0],
    required_evaluator_ids: evaluators.slice(1),
    focus_case_ids: rows.length
      ? [...new Set(rows.map((x) => x.evaluation_set_case_id))]
      : undefined,
  };
}
export function formRequest(values: StartValues) {
  const {
    scope_mode = "auto",
    components = [],
    title,
    primary_evaluator_id,
    required_evaluator_ids = [],
    ...rest
  } = values;
  const scope = componentScope(scope_mode, components);
  if (
    !scope ||
    !title?.trim() ||
    !rest.agent_id ||
    !rest.agent_version_no ||
    (rest.trace_sources
      ? !rest.trace_sources.length ||
        (rest.trace_sources.every((s) => "agent_evaluation_id" in s)
          ? !rest.diagnosis?.finding_ids.length
          : !rest.issues?.length || rest.issues.some((x) => !x.evidence.length))
      : !rest.evaluation_set_id || !primary_evaluator_id) ||
    rest.case_ids?.length === 0 ||
    rest.focus_case_ids?.some(
      (i) => rest.case_ids && !rest.case_ids.includes(i)
    )
  )
    return null;
  return {
    ...rest,
    title: title.trim(),
    primary_evaluator_id,
    required_evaluator_ids: required_evaluator_ids.filter(
      (id) => id !== primary_evaluator_id
    ),
    ...scope,
  };
}
export const sourceKey = (s: TraceSource) =>
  "trajectory_id" in s
    ? [s.conversation_id, "execution", s.trajectory_id].join(":")
    : [s.conversation_id, s.assistant_message_id, s.reply_revision].join(":");
export function mergeSelection<T extends { source: TraceSource }>(
  current: T[],
  rows: T[],
  add: boolean
) {
  const next = new Map(current.map((row) => [sourceKey(row.source), row]));
  rows.forEach((row) => {
    const key = sourceKey(row.source);
    if (add) next.set(key, row);
    else next.delete(key);
  });
  return [...next.values()];
}
// A selected subset is a new session. Later turns replay the candidate's own preceding answers.
export function orderedTaskCases<
  T extends {
    session_id?: string;
    turn_order?: number;
    inputs: PrivateCase["inputs"];
  },
>(rows: T[]): T[] {
  const sessions = new Map<string, number[]>();
  rows.forEach((row, index) => {
    if (!row.session_id) return;
    const group = sessions.get(row.session_id) ?? [];
    group.push(index);
    sessions.set(row.session_id, group);
  });
  const ordered = [...rows];
  for (const group of sessions.values()) {
    group.sort((a, b) => (rows[a].turn_order ?? 0) - (rows[b].turn_order ?? 0));
    group.forEach((index, i) => {
      const row = rows[index];
      ordered[index] = {
        ...row,
        turn_order: i + 1,
        inputs: i ? { ...row.inputs, context: undefined } : row.inputs,
      };
    });
  }
  return ordered;
}

export function taskInputKey(inputs: PrivateCase["inputs"]) {
  return JSON.stringify([
    inputs.query.trim().replace(/\s+/g, " ").toLowerCase(),
    (inputs.attachment_refs ?? [])
      .map((s) => s.trim())
      .filter(Boolean)
      .sort(),
  ]);
}

export function mergeTaskMaterial(
  rows: PrivateCase[],
  reviewed: TaskTraceReview["cases"],
  targets: TraceSource[]
) {
  const ids = new Set(reviewed.map((r) => sourceKey(r.source)));
  const keep = rows.filter((r) =>
    r.source
      ? !ids.has(sourceKey(r.source))
      : r.inputs.query.trim() ||
        r.label.answer?.trim() ||
        r.label.requirements?.length ||
        r.inputs.attachment_refs?.length ||
        r.inputs.context?.trim()
  );
  const original = new Set(targets.map(sourceKey));
  const added = reviewed.map(
    ({ source, inputs, label, session_id, turn_order, review }) => ({
      source,
      inputs,
      label,
      session_id,
      turn_order,
      review,
      is_target: original.has(sourceKey(source)),
    })
  );
  return [...keep, ...added];
}

export function reviewedCases(drafts: TraceDraft[]) {
  // Preview assigns turns after the last case already in the destination.
  // Keep that starting point when earlier turns were removed.
  const next = new Map<string, number>();
  for (const { session_id, turn_order, duplicate } of drafts) {
    if (session_id && turn_order && !duplicate)
      next.set(
        session_id,
        Math.min(next.get(session_id) ?? turn_order, turn_order)
      );
  }
  return drafts
    .filter((d) => !d.excluded && !d.duplicate)
    .sort((a, b) => (a.turn_order ?? 0) - (b.turn_order ?? 0))
    .map(({ source, inputs, label, session_id }) => {
      const turn_order = session_id && next.get(session_id);
      if (session_id && turn_order) next.set(session_id, turn_order + 1);
      const requirements = label.requirements
        ?.map((r) => r.trim())
        .filter(Boolean);
      return {
        source,
        inputs,
        label: {
          answer: label.answer.trim(),
          ...(requirements?.length ? { requirements } : {}),
        },
        ...(session_id && turn_order ? { session_id, turn_order } : {}),
      };
    });
}
export type ReplySnapshot = Pick<
  ApiMessage,
  | "role"
  | "status"
  | "message_id"
  | "source_run_id"
  | "reply_revision"
  | "feedback_revision"
  | "opinion_flag"
  | "comment"
>;

export function verifiedReply(
  messages: ApiMessage[],
  {
    messageId,
    runId,
    saved,
  }: { messageId?: number; runId?: string; saved?: ReplySnapshot }
) {
  if (!messageId && !runId) return;
  // A newer copy of the same message takes precedence, including failed or regenerated replies.
  const current = messages.find((m) =>
    messageId
      ? m.message_id === messageId
      : m.source_run_id === runId && m.role === "assistant"
  );
  const m = current ?? (messageId ? saved : undefined);
  if (
    m?.role === "assistant" &&
    m.status === "completed" &&
    m.message_id &&
    m.reply_revision &&
    (!messageId || m.message_id === messageId) &&
    (!runId || m.source_run_id === runId) &&
    (!saved || saved.reply_revision === m.reply_revision)
  )
    return m;
}
export function feedbackPayload(
  message: ReplySnapshot,
  opinion: "Y" | "N" | null,
  comment?: string
) {
  return {
    message_id: message.message_id!,
    reply_revision: message.reply_revision,
    ...(message.feedback_revision != null
      ? { feedback_revision: message.feedback_revision }
      : {}),
    opinion,
    ...(comment === undefined ? {} : { comment: comment.trim() || null }),
  };
}
export const artifactKey = (c: Change) =>
  (c.component === "prompt"
    ? "prompt"
    : c.component.startsWith("tool")
      ? "tool"
      : "skill") +
  ":" +
  (c.binding_id ?? "");
export const changeKey = (c: Change) =>
  [artifactKey(c), c.tool_id, c.skill_id, c.field_path].join(":");
export const validationPassed = (reason?: string) =>
  reason === "two_stage_improvement_confirmed" ||
  reason === "joint_passed" ||
  reason === "qualified";

export const reviewRejected = (status?: string, reason?: string) =>
  status === "REJECTED" && validationPassed(reason);

export function candidateStep(task: TaskRow) {
  const actions = task.candidate_actions ?? [];
  if (
    ["published", "mounted", "stale", "unbound"].includes(task.display_status)
  )
    return;
  if (actions.includes("publish"))
    return task.validation_summary?.destination?.kind === "workbench_mount"
      ? "goMount"
      : "goPublish";
  if (actions.includes("approve")) return "goReview";
  if (actions.includes("validate")) return "goValidate";
}
export function taskSource(task: TaskRow, e: (key: string) => string) {
  const source = task.source_summary;
  if (task.kind === "online")
    return e(task.trigger === "auto" ? "autoTrace" : "manualTrace");
  if (source?.source_evaluation_id)
    return e("fromReport") + " #" + source.source_evaluation_id;
  if (source?.origin === "trace") return e("fromTrace");
  if (source?.evaluation_set_name) return source.evaluation_set_name;
  return (
    e("set") +
    (source?.evaluation_set_id ? " #" + source.evaluation_set_id : "")
  );
}

export function taskLinkLabel(task: TaskRow) {
  if (task.actions?.includes("draft")) return "viewSuggestion";
  if (["QUEUED", "RUNNING"].includes(task.status)) return "viewProgress";
  if (["mounted", "published"].includes(task.display_status))
    return "viewResult";
  if (
    ["unbound", "stale", "failed", "no_improvement"].includes(
      task.display_status
    )
  )
    return "viewReason";
  return "see";
}

export function validGroups(groups: Partial<CaseGroups>) {
  const ids = VALIDATION_GROUPS.flatMap((k) => groups[k] ?? []);
  return (
    VALIDATION_GROUPS.every((k) => groups[k]?.length) &&
    new Set(ids).size === ids.length
  );
}
export function unboundSkill(release?: Release) {
  return !!(
    release?.skill_id &&
    !release.agent_version_no &&
    !release.workbench_version
  );
}
export function canPublish(
  c: {
    candidate_id: number;
    status: string;
    content_digest: string;
    approved_target?: Target;
    actions: readonly string[];
    release?: Release;
  },
  approvedId?: number | null
) {
  return !!(
    c.candidate_id === approvedId &&
    c.status === "APPROVED" &&
    c.content_digest &&
    c.approved_target &&
    c.actions.includes("publish") &&
    !c.release?.skill_id &&
    !c.release?.agent_version_no
  );
}
