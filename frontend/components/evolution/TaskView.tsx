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
import { MessageSquare, GitCompare } from "lucide-react";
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
  Change,
  EvolutionAttempt,
  EvolutionTask,
  TaskAction,
  TaskRow,
} from "@/types/evolution";
import { Trial } from "./Trial";
import { Artifacts } from "./Artifacts";
import {
  Diff,
  ChangeComparison,
  Report,
  Verification,
  ReleaseInfo,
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

function OriginalDiagnosis({
  text,
  before,
}: {
  text: string;
  before?: Change["before"];
}) {
  const e = useEvolutionText();
  const { locale } = useEvolutionAccess();
  if (locale !== "zh" || !/[a-z]{3}/i.test(text) || /[一-龥]/.test(text))
    return <div className="whitespace-pre-wrap break-words">{text}</div>;
  return (
    <>
      {typeof before === "string" && /[一-龥]/.test(before) && (
        <div>
          <strong>{e("previousRule")}</strong>
          <Typography.Paragraph
            className="!mb-0 whitespace-pre-wrap break-words"
            ellipsis={{ rows: 4, expandable: true, symbol: e("expandRule") }}
          >
            {before}
          </Typography.Paragraph>
        </div>
      )}
      <details>
        <summary className="cursor-pointer text-[var(--color-brand)]">
          {e("viewOriginalExplanation")}
        </summary>
        <p>{text}</p>
      </details>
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
  const scope = t.evaluation_scope;
  const uncovered =
    scope?.available_case_count != null
      ? scope.available_case_count - scope.case_count
      : 0;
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
  const workbench = destination
    ? destination.kind === "workbench_mount"
    : source?.workbench_version != null && !version;
  const conversation = destination?.conversation_id ?? source?.conversation_id;
  const chat = workbench
    ? access.workbench &&
      conversation &&
      "/workbench?conversation_id=" + conversation
    : access.chat && agentId && "/newchat?agent_id=" + agentId;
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
          {c?.actions?.includes("trial") && !release && (
            <Trial
              key={c.content_digest}
              candidate={c}
              label={e("tryCandidate")}
            />
          )}
          {!!chat && (
            <Space>
              {!workbench && (
                <Typography.Text type="secondary">{e("live")}</Typography.Text>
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
      {(diagnosis || continuation) && (
        <Card title={e("question")} size="small">
          <Flex vertical gap={8}>
            {diagnosis && (
              <OriginalDiagnosis
                text={diagnosis}
                before={
                  c?.delta?.component !== "skill_script" &&
                  !c?.delta?.restricted
                    ? c?.delta?.before
                    : undefined
                }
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
        {c?.cumulative_diff.length ? (
          <Collapse
            key={c.candidate_id}
            defaultActiveKey={c.cumulative_diff.map(changeKey)}
            size="small"
            items={c.cumulative_diff.map((d) => ({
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
                </Space>
              ),
              children: (
                <Flex vertical gap={8}>
                  <ChangeComparison
                    change={d}
                    left={e("before")}
                    right={e("after")}
                  />
                  <Button
                    className="self-end"
                    type="link"
                    size="small"
                    onClick={() => setOpen({ key: artifactKey(d) })}
                  >
                    {e("viewArtifact")}
                  </Button>
                </Flex>
              ),
            }))}
          />
        ) : (
          <Typography.Text type="secondary">
            {e(current.error ? "restricted" : "noChange")}
          </Typography.Text>
        )}
      </Card>
      {!!(
        validation ||
        c?.reason ||
        a?.report_evaluation_id ||
        release ||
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
            {release && <ReleaseInfo release={release} source={source} />}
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
        </Card>
      )}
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
