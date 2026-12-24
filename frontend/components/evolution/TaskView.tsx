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
import { useQuery } from "@tanstack/react-query";
import { readable, selectedSeed } from "@/lib/diagnosis";
import { MessageSquare } from "lucide-react";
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
  reviewRejected,
} from "@/lib/evolution";
import type {
  EvolutionAttempt,
  EvolutionTask,
  TaskAction,
  TaskRow,
} from "@/types/evolution";
import { CandidateActions, releaseTarget } from "./CandidateActions";
import { Step } from "./Diagnosis";
import type { StepReference } from "@/types/evolution";
import {
  Diff,
  ChangeComparison,
  Report,
  Verification,
  ReleaseInfo,
  CaseEvidence,
  EvaluationScope,
  passRate,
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
      {e(
        status === "failed"
          ? task.kind === "offline" &&
            task.latest_phase &&
            ["BASELINE", "TARGET_EVAL", "FULL_EVAL", "VALIDATING"].includes(
              task.latest_phase
            )
            ? "runInterrupted"
            : "failedState"
          : status
      )}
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

function OriginalDiagnosis({
  text,
  report,
  targets,
}: {
  text: string;
  report?: number;
  targets?: number[];
}) {
  const e = useEvolutionText();
  const { scope, locale, evaluation } = useEvolutionAccess();
  const target = targets?.length === 1 ? targets[0] : undefined;
  const legacy =
    locale === "zh" && /[a-z]{3}/i.test(text) && !/[一-龥]/.test(text);
  const enabled = legacy && evaluation && !!report && !!target;
  const result = useQuery({
    queryKey: ["originalAnswer", ...scope, report, target],
    enabled,
    queryFn: ({ signal }) =>
      evolutionService.reportAnswers(report!, signal, target),
    retry: false,
    gcTime: 0,
  });
  if (enabled && result.isLoading) return <Spin size="small" />;
  const row = enabled && !result.isError && result.data?.get(target!);
  if (!row || !row.question || row.answer == null)
    return <div className="whitespace-pre-wrap break-words">{text}</div>;
  return (
    <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 whitespace-pre-wrap break-words">
      <dt className="font-medium">{e("diagnosis.question")}</dt>
      <dd className="m-0">{readable(row.question)}</dd>
      <dt className="font-medium">{e("diagnosis.actual")}</dt>
      <dd className="m-0">{readable(row.answer) || "—"}</dd>
      {row.expected != null && (
        <>
          <dt className="font-medium">{e("diagnosis.expected")}</dt>
          <dd className="m-0">{readable(row.expected) || "—"}</dd>
        </>
      )}
    </dl>
  );
}

function Basis({ origin }: { origin: EvolutionAttempt }) {
  const e = useEvolutionText();
  const access = useEvolutionAccess();
  const [step, show] = useState<StepReference>();
  if (origin.operation !== "trace_first" || !Array.isArray(origin.evidence))
    return null;
  return (
    <Flex wrap gap={6}>
      {origin.evidence.map((ref: StepReference, i) => {
        const label = [
          e("diagnosis.evidence"),
          ref.name ?? ref.node_id,
          ref.agent_version_no && "v" + ref.agent_version_no,
        ]
          .filter(Boolean)
          .join(" · ");
        return access.observe && ref.conversation_id && ref.trajectory_id ? (
          <Button key={i} type="link" onClick={() => show(ref)}>
            {label}
          </Button>
        ) : (
          <Tag key={i}>{label}</Tag>
        );
      })}
      {step && access.observe && (
        <Step reference={step} close={() => show(undefined)} />
      )}
    </Flex>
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
  const failure = useEvolutionError();
  const [start, setStart] = useState(false);
  const [offline, setOffline] = useState(false);
  const latest = t.attempts.at(-1);
  const c =
    !current.error &&
    preferred &&
    current.data?.candidate_id === preferred &&
    current.data.task_id === t.task_id
      ? current.data
      : undefined;
  const target = c && releaseTarget(t, c);
  const a =
    (preferred
      ? t.attempts.find((a) => a.candidate_id === preferred)
      : undefined) ?? latest;
  const validation = c?.validation ?? t.validation_summary;
  const scope = t.evaluation_scope;
  const uncovered =
    scope?.available_case_count != null
      ? scope.available_case_count - scope.case_count
      : 0;
  const stopInResults =
    t.stop_reason &&
    (t.stop_reason === validation?.reason || t.stop_reason === c?.reason);
  const release = t.release ?? c?.release;
  const resourceTags = new Map(
    release?.resource_versions?.map((item) => [
      item.kind + ":" + item.binding_id,
      item,
    ])
  );
  const version = release?.agent_version_no;
  const destination = c?.approved_target;
  const agentId = destination
    ? destination.agent_id
    : t.kind === "offline" || !release
      ? t.agent_id
      : undefined;
  const source = t.source_summary;
  const workbench = !!release?.workbench_version;
  const conversation = destination?.conversation_id ?? source?.conversation_id;
  const chat = workbench
    ? access.workbench &&
      conversation &&
      "/workbench?conversation_id=" + conversation
    : !!version && access.chat && agentId && "/newchat?agent_id=" + agentId;
  const diagnosis =
    a?.diagnosis || t.suggestion?.summary || t.suggestion?.title;
  const continuation =
    t.suggestion?.kind === "offline" &&
    !!t.suggestion.findings?.length &&
    access.observe &&
    source?.conversation_id &&
    source.assistant_message_id &&
    source.reply_revision
      ? {
          findings: t.suggestion.findings,
          record: {
            conversation_id: source.conversation_id,
            assistant_message_id: source.assistant_message_id,
            reply_revision: source.reply_revision,
            feedback_revision: source.feedback_revision ?? 0,
          },
        }
      : undefined;
  const failed = t.kind === "offline" && t.status === "FAILED";
  const recovery = useQuery({
    queryKey: ["recoverEvolution", ...access.scope, t.task_id, t.diagnosis],
    enabled: start && failed && !!t.diagnosis,
    retry: false,
    queryFn: async ({ signal }) => {
      const { report } = await evolutionService.diagnosisDetail(
        t.diagnosis!.history_id,
        signal
      );
      const seed = selectedSeed(report, t.diagnosis!.finding_ids, t.title, "");
      return { ...seed, objective: t.objective };
    },
  });
  const problem = latest?.failure;
  const reason = t.stop_reason ?? "execution_failed";
  const hint =
    reason === "root_answer_missing"
      ? "checkAnswer"
      : reason === "tool_service_unavailable"
        ? "checkTool"
        : reason === "candidate_not_effective"
          ? "checkBinding"
          : reason === "runtime_mismatch"
            ? "runtime_mismatch"
            : problem?.step === "score"
              ? "checkEvaluator"
              : "checkExecution";
  const rebuild = t.kind === "offline" && t.stop_reason === "runtime_mismatch";
  return (
    <Flex vertical gap={16}>
      <Flex align="center" justify="space-between" wrap gap={12}>
        <Space wrap>
          <Typography.Title level={3} className="!m-0">
            {t.title}
          </Typography.Title>
          <TaskBadge task={t} />
        </Space>
        <Space wrap>
          {!!chat && (
            <Space>
              {!workbench && (
                <Typography.Text type="secondary">
                  {e("live")}
                  {agentId === t.agent_id && t.production_version
                    ? " v" + t.production_version
                    : ""}
                </Typography.Text>
              )}
              <Link
                href={chat}
                title={workbench ? e("openWorkbench") : e("chatLive")}
                className="inline-flex h-9 items-center gap-2 rounded-base !bg-[var(--color-brand)] px-4 font-medium !text-white hover:opacity-90"
              >
                <MessageSquare size={17} />
                {e("goChat")}
              </Link>
            </Space>
          )}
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
        </Space>
      </Flex>
      {failed && (
        <Alert
          type="warning"
          showIcon
          title={[e("runInterrupted"), latest && e(latest.phase.toLowerCase())]
            .filter(Boolean)
            .join(" · ")}
          description={
            <Flex vertical gap={6}>
              {source?.evaluation_set_name && (
                <span>
                  {e("set")} · {source.evaluation_set_name}
                </span>
              )}
              {problem?.case_id && (
                <div>
                  <strong>
                    {e(problem.prefix ? "prefixFailed" : "failedCase")} #
                    {problem.case_id}
                  </strong>
                  {problem.turn
                    ? " · " + e("turnNumber", { count: problem.turn })
                    : ""}
                  <div className="break-words">{problem.question}</div>
                </div>
              )}
              {problem && (
                <span>
                  {e("failedStep." + problem.step)} · {e("scored")}{" "}
                  {problem.completed}/{problem.total}
                </span>
              )}
              <span>{e(reason)}</span>
              {hint !== reason && <span>{e(hint)}</span>}
              <Flex align="center" wrap gap={10}>
                {t.actions?.includes("retry") && (
                  <Button onClick={() => setStart(true)}>
                    {e("adjustAndRestart")}
                  </Button>
                )}
                {latest?.report_evaluation_id && access.evaluation && (
                  <Report id={latest.report_evaluation_id} />
                )}
              </Flex>
              <details>
                <summary className="cursor-pointer">
                  {e("technicalDetails")}
                </summary>
                <code className="break-all">
                  {[reason, latest?.phase, problem?.execution_id]
                    .filter(Boolean)
                    .join(" · ")}
                </code>
              </details>
            </Flex>
          }
        />
      )}
      {t.review_reason && (
        <Alert
          type="info"
          title={e("review_rejected")}
          description={t.review_reason}
        />
      )}
      {t.validation_missing?.map((k) => (
        <Alert key={k} type="info" title={e(k)} />
      ))}
      {!failed &&
        !step &&
        !t.review_reason &&
        t.stop_reason &&
        (!release ||
          t.status === "FAILED" ||
          !!latest?.gaps?.length ||
          !["no_issue", "round_limit"].includes(t.stop_reason)) &&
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
      {(diagnosis || continuation) && (
        <Card title={e("question")} size="small">
          <Flex vertical gap={8}>
            {diagnosis && (
              <OriginalDiagnosis
                text={diagnosis}
                report={validation?.baseline?.report_evaluation_id}
                targets={a?.target_ids}
              />
            )}
            {continuation && (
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
                      trace_sources: [continuation.record],
                      issues: continuation.findings.map(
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
          </Flex>
        </Card>
      )}
      {!t.stop_reason && <DiagnosticGaps gaps={a?.gaps} />}
      <Card title={e("changes")} size="small" loading={current.isLoading}>
        {current.error ? (
          <Alert
            type="error"
            title={failure(current.error)}
            action={
              <Button onClick={() => current.refetch()}>{e("load")}</Button>
            }
          />
        ) : c?.cumulative_diff.length ? (
          <Collapse
            key={c.candidate_id}
            defaultActiveKey={c.cumulative_diff.map(changeKey)}
            size="small"
            items={c.cumulative_diff.map((d) => {
              const pin = !d.restricted && resourceTags.get(artifactKey(d));
              return {
                key: changeKey(d),
                label: (
                  <Space wrap>
                    <strong>{e(d.component)}</strong>
                    <Typography.Text type="secondary">
                      {d.name ||
                        (!d.restricted &&
                          typeof d.after === "object" &&
                          d.after?.name) ||
                        d.field_path}
                      {d.component.startsWith("tool_") &&
                        d.component !== "tool_description" &&
                        d.name &&
                        " · " + d.field_path}
                    </Typography.Text>
                    {pin && (
                      <Tag>
                        {pin.previous_no && "v" + pin.previous_no + " → "}v
                        {pin.version_no}
                      </Tag>
                    )}
                  </Space>
                ),
                children: (
                  <>
                    {d.origin && !d.restricted && <Basis origin={d.origin} />}
                    <ChangeComparison
                      change={d}
                      left={e("before")}
                      right={e("after")}
                    />
                  </>
                ),
              };
            })}
          />
        ) : (
          <Typography.Text type="secondary">{e("noChange")}</Typography.Text>
        )}
      </Card>
      {!failed &&
        !!(
          validation ||
          c?.reason ||
          a?.report_evaluation_id ||
          uncovered > 0
        ) && (
          <Card title={e("effect")} size="small">
            <Flex vertical gap={8}>
              {validation?.rule_warning && (
                <Alert
                  type="warning"
                  showIcon
                  title={e("ruleReview")}
                  description={validation.rule_warning}
                />
              )}
              {uncovered > 0 && (
                <Flex wrap gap={6}>
                  <Tag color="warning">
                    {e("frozenOutside", { count: uncovered })}
                  </Tag>
                  <Typography.Text type="secondary">
                    {e("notCoveredHint")}
                  </Typography.Text>
                </Flex>
              )}
              <Verification
                overview
                validation={validation}
                candidateStatus={c?.status ?? t.candidate_status}
                reason={c?.reason}
                reportId={a?.report_evaluation_id}
              />
            </Flex>
          </Card>
        )}
      {(release || (access.observe && source?.conversation_id)) && (
        <Flex gap={12} align="center" wrap justify="space-between">
          {release && (
            <ReleaseInfo
              release={{
                ...release,
                resource_versions: release.resource_versions?.filter(
                  (item) =>
                    !c?.cumulative_diff.some(
                      (d) =>
                        artifactKey(d) === item.kind + ":" + item.binding_id
                    )
                ),
              }}
              source={source}
            />
          )}
          <Space wrap>
            {access.agents && !!agentId && !!version && (
              <Link href={"/agents/" + agentId + "?versions=1"}>
                {e("versions")}
              </Link>
            )}
            {access.observe && !!agentId && !!version && (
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
      )}
      <details
        key={String(inProgress(t))}
        open={inProgress(t)}
        className="rounded-lg border p-3"
      >
        <summary className="cursor-pointer">
          <Space wrap size={16}>
            <strong>
              {e("history")} ({t.attempts.length})
            </strong>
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
        </summary>
        <Flex vertical gap={10} className="mt-3">
          <EvaluationScope scope={scope} />
          {!!validation?.evidence?.length && (
            <Collapse
              size="small"
              items={[
                {
                  key: "evidence",
                  label: e("evidence"),
                  children: <CaseEvidence rows={validation.evidence} />,
                },
              ]}
            />
          )}
          {validation?.target && (
            <Space wrap>
              <strong>{e("target_eval")}</strong>
              {e("passRate")} {passRate(validation.target)}
              <Report id={validation.target.report_evaluation_id} />
            </Space>
          )}
          {!failed && (step || release) && t.stop_reason && !stopInResults && (
            <Typography.Text type="secondary">
              {e(t.stop_reason)}
            </Typography.Text>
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
                    : r.result === "ACCEPTED" &&
                        r.candidate_status === "REJECTED"
                      ? "reviewRejectedAfterPass"
                      : r.result?.toLowerCase();
              const currentStep =
                !!r.candidate_id && r.candidate_id === preferred;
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
                reportId !== validation?.baseline?.report_evaluation_id &&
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
                    !(failed && r === latest) &&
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
                  {showReport && <Report id={reportId} />}
                </li>
              );
            })}
          </ol>
        </Flex>
      </details>
      {c &&
        c.actions?.some((action) =>
          ["approve", "validate", "reject", "revise", "publish"].includes(
            action
          )
        ) &&
        !release &&
        !["stale", "published", "mounted", "unbound"].includes(
          t.display_status
        ) && (
          <Flex
            align="center"
            justify="space-between"
            gap={12}
            wrap
            className="sticky bottom-0 z-10 border-t bg-white py-3"
            role="group"
            aria-label={e("next")}
          >
            <span className="text-sm text-gray-600">
              {target?.kind === "workbench_mount"
                ? e("workbench_mount") + " #" + target.conversation_id
                : [
                    target?.agent_id && target.agent_id !== t.agent_id
                      ? "#" + target.agent_id
                      : t.agent_name || "#" + t.agent_id,
                    (target?.base_version ?? t.base_version) &&
                      "v" + (target?.base_version ?? t.base_version),
                  ]
                    .filter(Boolean)
                    .join(" · ")}
            </span>
            <CandidateActions
              key={c.candidate_id + ":" + c.status}
              task={t}
              candidate={c}
              label={"C" + (a?.attempt_no ?? c.candidate_id)}
              resumeSet={
                resume?.candidateId === preferred ? resume?.setId : undefined
              }
            />
          </Flex>
        )}
      {start && recovery.isLoading && <Spin />}
      {start && recovery.error && (
        <Alert
          type="error"
          title={e("validation_changed")}
          action={
            <Button onClick={() => setStart(false)}>{e("cancel")}</Button>
          }
        />
      )}
      {start && (!failed || !t.diagnosis || recovery.data) && (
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
            ...recovery.data,
          }}
          onClose={() => setStart(false)}
        />
      )}
    </Flex>
  );
}
