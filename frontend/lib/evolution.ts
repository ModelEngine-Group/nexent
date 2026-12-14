// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { SCOPE_GROUPS, VALIDATION_GROUPS } from "@/const/evolution";
import type { ApiMessage } from "@/types/conversation";
import type {
  Change,
  ComponentId,
  EvolutionAttempt,
  EvolutionScope,
  ReportInput,
  TaskRow,
  Source,
  StartValues,
  TraceDraft,
  Revision,
  CaseGroups,
  StageSummary,
  Target,
  Release,
} from "@/types/evolution";

export const groupComponents = (group: keyof typeof SCOPE_GROUPS) =>
  SCOPE_GROUPS[group];
export function componentScope(
  mode: "auto" | "custom",
  components: ComponentId[],
  config: boolean
): EvolutionScope | null {
  if (mode === "auto") return { scope_mode: "auto", allow_tool_config: config };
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
    allow_tool_config = false,
    title,
    primary_evaluator_id,
    required_evaluator_ids = [],
    ...rest
  } = values;
  const scope = componentScope(scope_mode, components, allow_tool_config);
  if (
    !scope ||
    !title?.trim() ||
    !rest.agent_id ||
    !rest.agent_version_no ||
    !rest.evaluation_set_id ||
    !primary_evaluator_id ||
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
export const sourceKey = (s: Source) =>
  [s.conversation_id, s.assistant_message_id, s.reply_revision].join(":");
export function mergeSelection<T extends { source: Source }>(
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
export function reviewedCases(drafts: TraceDraft[]) {
  // Preview assigns turns after the last case already in the destination.
  // Keep that starting point when earlier turns were not reviewed.
  const next = new Map<string, number>();
  for (const { session_id, turn_order, duplicate } of drafts) {
    if (session_id && turn_order && !duplicate)
      next.set(
        session_id,
        Math.min(next.get(session_id) ?? turn_order, turn_order)
      );
  }
  return drafts
    .filter((d) => d.verified && !d.duplicate && d.label.answer.trim())
    .sort((a, b) => (a.turn_order ?? 0) - (b.turn_order ?? 0))
    .map(({ source, inputs, label, session_id }) => {
      const turn_order = session_id && next.get(session_id);
      if (session_id && turn_order) next.set(session_id, turn_order + 1);
      return {
        source,
        inputs,
        label,
        ...(session_id && turn_order ? { session_id, turn_order } : {}),
        review: "human_verified" as const,
      };
    });
}
export function verifiedReply(
  messages: ApiMessage[],
  { messageId, runId }: { messageId?: number; runId?: string }
) {
  if (!messageId && !runId) return;
  return messages.find(
    (m) =>
      m.role === "assistant" &&
      m.status === "completed" &&
      m.message_id &&
      m.reply_revision &&
      (!messageId || m.message_id === messageId) &&
      (!runId || m.source_run_id === runId)
  );
}
export function feedbackPayload(
  message: ApiMessage,
  opinion: "Y" | "N" | null,
  comment?: string
) {
  return {
    message_id: message.message_id!,
    reply_revision: message.reply_revision,
    opinion,
    ...(comment === undefined ? {} : { comment: comment.trim() || null }),
  };
}
export const revisionKey = (r: Pick<Revision, "kind" | "binding_id">) =>
  r.kind + ":" + (r.binding_id ?? "");
export const artifactKey = (c: Change) =>
  revisionKey({
    kind:
      c.component === "prompt"
        ? "prompt"
        : c.component.startsWith("tool")
          ? "tool"
          : "skill",
    binding_id: c.binding_id,
  });
export const changeKey = (c: Change) =>
  [artifactKey(c), c.tool_id, c.skill_id, c.field_path].join(":");
export function artifactDiff(from: Change[], to: Change[]) {
  const a = new Map(from.map((c) => [changeKey(c), c])),
    b = new Map(to.map((c) => [changeKey(c), c]));
  return Array.from(new Set([...a.keys(), ...b.keys()]), (k) => {
    const old = a.get(k),
      updated = b.get(k);
    const restricted = old?.restricted || updated?.restricted;
    return {
      ...(updated || old!),
      before: restricted ? undefined : old ? old.after : updated?.before,
      after: restricted ? undefined : updated ? updated.after : old?.before,
      restricted,
    };
  }).filter(
    (d) =>
      d.restricted ||
      d.before === undefined ||
      d.after === undefined ||
      JSON.stringify(d.before) !== JSON.stringify(d.after)
  );
}
export function resolveRevision(
  attempts: EvolutionAttempt[],
  candidateId: number | undefined,
  key: string
) {
  const byId = new Map(attempts.map((a) => [a.candidate_id, a]));
  let id: number | undefined | null = candidateId;
  while (id) {
    const a = byId.get(id);
    if (!a) return;
    if (a.artifact_revision && revisionKey(a.artifact_revision) === key)
      return a;
    id = a.parent_id;
  }
}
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

export function candidateFor(t: {
  attempts: EvolutionAttempt[];
  selected_candidate_id?: number | null;
  approved_candidate_id?: number | null;
}) {
  const latest = t.attempts.findLast((a) => a.candidate_id);
  return (
    t.approved_candidate_id ||
    (latest?.candidate_status === "DRAFT" && latest.candidate_id) ||
    t.selected_candidate_id ||
    latest?.candidate_id
  );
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
