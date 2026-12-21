// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Collapse,
  Flex,
  Space,
  Spin,
  Tag,
  Typography,
} from "antd";
import Link from "next/link";
import { ChevronRight, GitCompare } from "lucide-react";
import {
  inProgress,
  useEvolutionAccess,
  useTask,
  useCandidate,
  useEvolutionText,
  useEvolutionError,
  useEvolutionMutation,
} from "@/hooks/evolution/useEvolution";
import { evolutionService } from "@/services/evolutionService";
import {
  artifactKey,
  changeKey,
  candidateStep,
  taskSource,
  reviewRejected,
} from "@/lib/evolution";
import type {
  Change,
  EvolutionAttempt,
  EvolutionTask,
  TaskAction,
  TaskRow,
} from "@/types/evolution";
import { Artifacts } from "./Artifacts";
import {
  Diff,
  Report,
  Verification,
  ReleaseInfo,
  EvaluationScope,
} from "./Evidence";
import { StartTask } from "./StartTask";

export function TaskBadge({ task }: { task: TaskRow }) {
  const e = useEvolutionText();
  const status = (task.display_status || task.status).toLowerCase();
  if (
    status === "completed" &&
    reviewRejected(task.candidate_status, task.validation_summary?.reason)
  )
    return <Tag>{e("reviewRejected")}</Tag>;
  return (
    <Tag
      color={
        ["published", "mounted"].includes(status)
          ? "success"
          : status === "failed"
            ? "error"
            : task.actions?.length || task.candidate_actions?.length
              ? "processing"
              : "default"
      }
    >
      {e(status === "failed" ? "failedState" : status)}
      {task.release?.agent_version_no && " v" + task.release.agent_version_no}
    </Tag>
  );
}

export function TaskButtons({ task }: { task: TaskRow }) {
  const { modal } = App.useApp();
  const e = useEvolutionText();
  const mutation = useEvolutionMutation(
    ({ action, script }: { action: TaskAction; script: boolean }) =>
      evolutionService.taskAction(
        task.task_id,
        action,
        action === "retry"
          ? ((task as EvolutionTask).attempts?.at(-1)?.attempt_id ??
              task.latest_attempt_id)
          : undefined,
        script
      )
  );
  const labels = {
    draft: e("toDraft"),
    retry: e("retry"),
    cancel: e("stop"),
    dismiss: e("dismiss"),
  };
  return (
    <Space wrap>
      {task.actions?.map((a) => (
        <Button
          key={a}
          type={a === "draft" ? "primary" : "default"}
          loading={mutation.isPending && mutation.variables?.action === a}
          disabled={mutation.isPending}
          onClick={() => {
            let script = false;
            modal.confirm({
              centered: true,
              title: labels[a],
              content: (
                <Flex vertical gap={8}>
                  {task.suggestion?.summary || task.title}
                  {a === "draft" && (
                    <Checkbox
                      onChange={(ev) => {
                        script = ev.target.checked;
                      }}
                    >
                      {e("includeScript")}
                    </Checkbox>
                  )}
                </Flex>
              ),
              okText: e("confirm"),
              cancelText: e("cancel"),
              onOk: () => mutation.mutate({ action: a, script }),
            });
          }}
        >
          {labels[a]}
        </Button>
      ))}
    </Space>
  );
}

function DiagnosticGaps({ gaps }: Pick<EvolutionAttempt, "gaps">) {
  const e = useEvolutionText();
  const access = useEvolutionAccess();
  if (!access.center || !gaps?.length) return null;
  return (
    <div>
      <strong>{e("diagnosticGaps")}</strong>
      <ul aria-label={e("diagnosticGaps")} className="mt-1 space-y-1">
        {gaps.map(({ issue_id, reason }) => (
          <li key={issue_id}>
            <Tag>{issue_id}</Tag> {e(reason)}
          </li>
        ))}
      </ul>
    </div>
  );
}

interface Resume {
  candidateId?: number;
  setId?: number;
}
export function TaskView({ id, resume }: { id: number; resume?: Resume }) {
  const task = useTask(id);
  const failure = useEvolutionError();
  const e = useEvolutionText();
  if (task.error)
    return (
      <Alert
        type="error"
        title={failure(task.error)}
        action={<Button onClick={() => task.refetch()}>{e("load")}</Button>}
      />
    );
  if (!task.data) return <Spin />;
  return <TaskDetail task={task.data} resume={resume} />;
}
const completedPhase: Record<string, string> = {
  DIAGNOSING: "diagnosisStage",
  GENERATING: "generationStage",
  VALIDATING: "validationStage",
};

function HistoryDelta({ id, task }: { id: number; task: EvolutionTask }) {
  const e = useEvolutionText();
  const query = useCandidate(id, task);
  const row = query.data;
  return row &&
    row.task_id === task.task_id &&
    row.candidate_id === id &&
    !query.error ? (
    <>
      <Diff changes={[row.delta]} left={e("before")} right={e("after")} />
      {task.source_summary?.private_set && (
        <Verification
          validation={row.validation}
          reason={row.reason}
          candidateStatus={row.status}
        />
      )}
    </>
  ) : query.error ? (
    <span>{e("restricted")}</span>
  ) : null;
}

function TaskExplanation({
  lines,
  excerpt,
  label,
}: {
  lines: [string, string | undefined][];
  excerpt?: Change["before"];
  label: string;
}) {
  const e = useEvolutionText();
  const { locale } = useEvolutionAccess();
  const original = lines.filter(([, value]) => value);
  if (!original.length) return null;
  const foreign = (text?: string) =>
    locale === "zh" &&
    !!text &&
    /[a-z]{3}/i.test(text) &&
    !/[一-龥]/.test(text);
  const render = ([key, value]: [string, string | undefined]) => (
    <div key={key}>
      {e(key)} · {value}
    </div>
  );
  const untranslated = original.filter(([, value]) => foreign(value));
  const rule =
    typeof excerpt === "string" && /[一-龥]/.test(excerpt)
      ? excerpt.trim()
      : "";
  return (
    <>
      {original.filter(([, value]) => !foreign(value)).map(render)}
      {!!untranslated.length && (
        <>
          {rule && (
            <div>
              <strong>{e(label)}</strong>
              <Typography.Paragraph
                className="!mb-0 whitespace-pre-wrap break-words"
                ellipsis={{
                  rows: 4,
                  expandable: true,
                  symbol: e("expandRule"),
                }}
              >
                {rule}
              </Typography.Paragraph>
            </div>
          )}
          <details>
            <summary className="cursor-pointer text-[var(--color-brand)]">
              {e("viewOriginalExplanation")}
            </summary>
            {untranslated.map(render)}
          </details>
        </>
      )}
    </>
  );
}

function TaskDetail({
  task: t,
  resume,
}: {
  task: EvolutionTask;
  resume?: Resume;
}) {
  const e = useEvolutionText();
  const access = useEvolutionAccess();
  const preferred = t.display_candidate_id ?? undefined;
  const step = preferred && candidateStep(t);
  const current = useCandidate(preferred, t);
  const [open, setOpen] = useState<(Resume & { key?: string }) | undefined>(
    () =>
      resume?.candidateId && preferred === resume.candidateId
        ? resume
        : undefined
  );
  const [start, setStart] = useState(false);
  const [offline, setOffline] = useState(false);
  const latest = t.attempts.at(-1);
  const c = current.error ? undefined : current.data;
  const a =
    (preferred
      ? t.attempts.find((a) => a.candidate_id === preferred)
      : undefined) ?? latest;
  const validation = c?.validation ?? t.validation_summary;
  const stopInResults =
    t.stop_reason &&
    (t.stop_reason === validation?.reason || t.stop_reason === c?.reason);
  const release = t.release ?? c?.release;
  const version = release?.agent_version_no;
  const destination = c?.approved_target;
  const agentId = destination
    ? destination.agent_id
    : t.kind === "offline" || !release
      ? t.agent_id
      : undefined;
  const source = t.source_summary;
  const rebuild = t.kind === "offline" && t.stop_reason === "runtime_mismatch";
  return (
    <Flex vertical gap={16}>
      <Flex align="center" justify="space-between" wrap gap={12}>
        <div>
          <Space wrap>
            <Typography.Title level={3} className="!m-0">
              {t.title}
            </Typography.Title>
            <TaskBadge task={t} />
          </Space>
          <div className="mt-2 text-[var(--color-text-secondary)]">
            {[
              e(t.kind),
              t.agent_name ||
                (t.agent_id ? "#" + t.agent_id : e("workbench_mount")),
              (t.base_version ?? t.agent_version_no) &&
                "v" + (t.base_version ?? t.agent_version_no),
              taskSource(t, e),
            ]
              .filter(Boolean)
              .join(" · ")}
          </div>
        </div>
        <Space wrap>
          <TaskButtons task={t} />
          {t.kind === "offline" &&
            (rebuild || ["CANCELLED", "NO_IMPROVEMENT"].includes(t.status)) && (
              <Button
                type={rebuild ? "primary" : "default"}
                onClick={() => setStart(true)}
              >
                {e(rebuild ? "rebuildBaseline" : "new")}
              </Button>
            )}
          {preferred && !step && (
            <Button
              type="primary"
              icon={<GitCompare size={16} />}
              onClick={() => setOpen({})}
            >
              {e("artifacts")}
            </Button>
          )}
        </Space>
      </Flex>
      {t.review_reason && (
        <Alert
          type="info"
          title={e("review_rejected")}
          description={t.review_reason}
        />
      )}
      <EvaluationScope scope={t.evaluation_scope} />
      {t.validation_missing?.map((k) => (
        <Alert key={k} type="info" title={e(k)} />
      ))}
      {step && (
        <Alert
          showIcon
          type="info"
          title={e(step + "Hint")}
          action={
            <Button type="primary" onClick={() => setOpen({})}>
              {e(step)}
            </Button>
          }
        />
      )}
      {!step &&
        !t.review_reason &&
        t.stop_reason &&
        (!stopInResults || !!latest?.gaps?.length) && (
          <Alert
            showIcon
            type={t.status === "FAILED" ? "error" : "info"}
            title={e(t.stop_reason)}
            description={
              access.center && latest?.gaps?.length ? (
                <DiagnosticGaps gaps={latest.gaps} />
              ) : undefined
            }
          />
        )}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <Card title={e("question")} size="small">
          <Flex vertical gap={8}>
            {t.suggestion && (
              <>
                {t.suggestion.title && t.suggestion.title !== t.title && (
                  <strong>{t.suggestion.title}</strong>
                )}
                {t.suggestion.summary && (
                  <Typography.Paragraph
                    className="!mb-0"
                    ellipsis={{
                      rows: 3,
                      expandable: true,
                      symbol: e("showMore"),
                    }}
                  >
                    {t.suggestion.summary}
                  </Typography.Paragraph>
                )}
                {t.suggestion.kind === "offline" &&
                  t.suggestion.findings?.length &&
                  access.observe &&
                  source?.conversation_id &&
                  source.assistant_message_id &&
                  source.reply_revision && (
                    <>
                      <Button onClick={() => setOffline(true)}>
                        {e("offlineContinue")}
                      </Button>
                      {offline && (
                        <StartTask
                          onClose={() => setOffline(false)}
                          seed={{
                            title: t.title,
                            objective: t.objective,
                            agent_id: t.agent_id,
                            agent_version_no: t.agent_version_no,
                            trace_sources: [
                              {
                                conversation_id: source.conversation_id,
                                assistant_message_id:
                                  source.assistant_message_id,
                                reply_revision: source.reply_revision,
                                feedback_revision:
                                  source.feedback_revision ?? 0,
                              },
                            ],
                            issues: t.suggestion.findings.map(
                              ({
                                cause,
                                expected,
                                verification,
                                evidence,
                                counterevidence,
                              }) => {
                                const refs = (items: typeof evidence) =>
                                  items.map(
                                    ({
                                      trajectory_id,
                                      node_id,
                                      span_id,
                                      trace_id,
                                    }) => ({
                                      trajectory_id,
                                      node_id,
                                      span_id,
                                      trace_id,
                                    })
                                  );
                                return {
                                  cause,
                                  expected,
                                  verification,
                                  evidence: refs(evidence),
                                  counterevidence: refs(counterevidence),
                                };
                              }
                            ),
                          }}
                        />
                      )}
                    </>
                  )}
              </>
            )}
            {t.scope_mode && (
              <Space wrap>
                {e(t.scope_mode)} ·{" "}
                {t.resolved_components?.map((k) => (
                  <Tag key={k}>{e(k)}</Tag>
                ))}
              </Space>
            )}
            {a?.actual_answer && (
              <div>
                {e("answer")} · {a.actual_answer}
              </div>
            )}
            {a?.expected_answer && (
              <div>
                {e("expected")} · {a.expected_answer}
              </div>
            )}
            <TaskExplanation
              label="previousRule"
              excerpt={
                c?.delta?.component !== "skill_script"
                  ? c?.delta?.before
                  : undefined
              }
              lines={[
                ["diagnosis", a?.diagnosis],
                ["recommendation", a?.recommended_action],
              ]}
            />
            {!t.stop_reason && <DiagnosticGaps gaps={a?.gaps} />}
          </Flex>
        </Card>
        <Card title={e("changes")} size="small" loading={current.isLoading}>
          <Flex vertical gap={8}>
            <TaskExplanation
              label="proposedRule"
              excerpt={
                c?.delta?.component !== "skill_script"
                  ? c?.delta?.after
                  : undefined
              }
              lines={[
                [
                  "rationale",
                  a?.rationale !== t.suggestion?.summary
                    ? a?.rationale
                    : undefined,
                ],
                [
                  "outcome",
                  a?.expected_behavior !== t.suggestion?.summary
                    ? a?.expected_behavior
                    : undefined,
                ],
              ]}
            />
            {c?.cumulative_diff.map((d) => (
              <button
                key={changeKey(d)}
                className="flex cursor-pointer items-center justify-between gap-4 rounded border border-[var(--color-border)] p-3 text-left hover:bg-[var(--color-hover)]"
                onClick={() => setOpen({ key: artifactKey(d) })}
              >
                <strong>{e(d.component)}</strong>
                <span>
                  {d.name ||
                    (typeof d.after === "object" && d.after?.name) ||
                    d.field_path}
                </span>
                <ChevronRight size={16} />
              </button>
            ))}
            {!c && (
              <Typography.Text type="secondary">
                {e(current.error ? "restricted" : "noChange")}
              </Typography.Text>
            )}
          </Flex>
        </Card>
        {!!(validation || c?.reason || a?.report_evaluation_id) && (
          <Card title={e("effect")} size="small">
            {validation?.rule_warning && (
              <Alert
                type="warning"
                showIcon
                title={e("ruleReview")}
                description={validation.rule_warning}
              />
            )}
            <Verification
              validation={validation}
              candidateStatus={c?.status ?? t.candidate_status}
              reason={c?.reason}
              reportId={a?.report_evaluation_id}
            />
          </Card>
        )}
        <Card
          title={e("destination")}
          size="small"
          className={
            !(validation || c?.reason || a?.report_evaluation_id)
              ? "md:col-span-2"
              : undefined
          }
        >
          <Flex vertical gap={8}>
            {version && (
              <strong>
                {e("publishedAt")} v{version}
              </strong>
            )}
            {t.production_version != null && agentId === t.agent_id && (
              <div>
                {e("live")} v{t.production_version}
              </div>
            )}
            {c?.approved_target && (
              <div>
                {e(c.approved_target.kind)} #
                {c.approved_target.agent_id ??
                  c.approved_target.conversation_id}
              </div>
            )}
            <ReleaseInfo release={release} source={source} />
            <Space wrap>
              {access.agents && !!agentId && (
                <Link href={"/agents/" + agentId + "?versions=1"}>
                  {e("versions")}
                </Link>
              )}
              {access.observe && !!agentId && version && (
                <Link
                  href={
                    "/observability?replies=1&agent_id=" +
                    agentId +
                    "&agent_version_no=" +
                    version
                  }
                >
                  {e("production")}
                </Link>
              )}
              {access.observe && source?.conversation_id && (
                <Link
                  href={
                    "/observability?replies=1&conversation_id=" +
                    source.conversation_id
                  }
                >
                  {e("traceSource")}
                </Link>
              )}
            </Space>
          </Flex>
        </Card>
      </div>
      <Space wrap size={16}>
        <strong>{e("history")}</strong>
        {t.consumed_runs != null &&
          (t.kind === "offline" || t.consumed_runs > 0) && (
            <span>
              {e("consumedRuns")} {t.consumed_runs}
            </span>
          )}
        {t.kind === "offline" && t.max_agent_runs !== undefined && (
          <span>
            {e("budgetLimit")} {t.max_agent_runs ?? e("unlimited")}
          </span>
        )}
      </Space>
      {step && t.stop_reason && !stopInResults && (
        <Typography.Text type="secondary">{e(t.stop_reason)}</Typography.Text>
      )}
      <ol
        aria-label={e("history")}
        className="divide-y divide-[var(--color-border)] rounded-base border border-[var(--color-border)]"
      >
        {t.attempts.map((r, index) => {
          const running = r === latest && inProgress(t) && !r.result;
          const identified =
            r.phase === "DIAGNOSING" &&
            r.result === "NO_CHANGE" &&
            !!t.attempts[index + 1]?.candidate_id;
          const outcome = running
            ? "running"
            : identified
              ? "identified"
              : r.candidate_status === "DRAFT" && !r.result
                ? "draft"
                : r.result === "ACCEPTED" && r.candidate_status === "REJECTED"
                  ? "reviewRejectedAfterPass"
                  : r.result?.toLowerCase();
          const currentStep = !!r.candidate_id && r.candidate_id === preferred;
          const historicalId = currentStep ? undefined : r.candidate_id;
          const gaps =
            access.center &&
            !(t.stop_reason ? r === latest : r === a) &&
            r.gaps?.length;
          const reportId = r.report_evaluation_id;
          const showReport =
            access.evaluation &&
            reportId &&
            reportId !== a?.report_evaluation_id &&
            ![validation?.target, validation?.full, validation?.joint].some(
              (stage) => stage?.report_evaluation_id === reportId
            );
          const label = (
            <Flex wrap align="center" gap={10}>
              <strong>
                {index + 1}.{" "}
                <span>
                  {e(completedPhase[r.phase] ?? r.phase.toLowerCase())}
                </span>
              </strong>
              {r.component && !identified && <span>{e(r.component)}</span>}
              {!!r.run_count && (
                <span>
                  {e("attemptRuns")} {r.run_count}
                </span>
              )}
              {outcome && (
                <Tag
                  color={
                    outcome === "accepted"
                      ? "success"
                      : outcome === "rejected"
                        ? "error"
                        : "default"
                  }
                >
                  {e(outcome)}
                </Tag>
              )}
              {r.reason &&
                !identified &&
                r.result !== "ACCEPTED" &&
                r.reason !== validation?.reason &&
                e(r.reason)}
            </Flex>
          );
          return (
            <li key={r.attempt_id} className="flex items-center gap-3 pr-4">
              <div className="min-w-0 flex-1">
                {r.rule_warning &&
                  r.rule_warning !== validation?.rule_warning && (
                    <Alert
                      type="warning"
                      showIcon
                      title={e("ruleReview")}
                      description={r.rule_warning}
                    />
                  )}
                {historicalId || gaps || r.planner || r.generator ? (
                  <Collapse
                    ghost
                    items={[
                      {
                        key: r.attempt_id,
                        label,
                        children: (
                          <Flex vertical gap={8}>
                            {(r.planner || r.generator) && (
                              <Space wrap>
                                {r.planner && <Tag>{e(r.planner)}</Tag>}
                                {r.generator && <Tag>{e(r.generator)}</Tag>}
                              </Space>
                            )}
                            {!!gaps && <DiagnosticGaps gaps={r.gaps} />}
                            {historicalId && (
                              <HistoryDelta id={historicalId} task={t} />
                            )}
                          </Flex>
                        ),
                      },
                    ]}
                  />
                ) : (
                  <div className="px-4 py-3">{label}</div>
                )}
              </div>
              {currentStep && (
                <Button type="link" size="small" onClick={() => setOpen({})}>
                  {e("viewArtifact")}
                </Button>
              )}
              {showReport && <Report id={reportId} />}
            </li>
          );
        })}
      </ol>
      {open && (
        <Artifacts
          id={t.task_id}
          initialKey={open.key}
          candidateId={open.candidateId}
          resumeSet={open.setId}
          onClose={() => setOpen(undefined)}
        />
      )}
      {start && (
        <StartTask
          seed={{
            title: t.title,
            evaluation_set_id: source?.evaluation_set_id,
            agent_id: t.agent_id,
            agent_version_no: t.agent_version_no,
            max_rounds: t.max_rounds,
            max_agent_runs: t.max_agent_runs ?? undefined,
            objective: t.objective,
            scope_mode: t.scope_mode,
            components: t.resolved_components,
          }}
          onClose={() => setStart(false)}
        />
      )}
    </Flex>
  );
}
