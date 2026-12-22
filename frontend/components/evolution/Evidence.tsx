// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  Alert,
  Card,
  Collapse,
  Descriptions,
  Flex,
  Tag,
  Typography,
  Space,
} from "antd";
import Link from "next/link";
import { OptimizationResults } from "./OptimizationResults";
import {
  useEvolutionAccess,
  useEvolutionText,
} from "@/hooks/evolution/useEvolution";
import {
  changeKey,
  reviewRejected,
  unboundSkill,
  validationPassed,
} from "@/lib/evolution";
import type {
  Change,
  FieldValue,
  StageSummary,
  EvolutionTask,
  ExecutionEvidence,
  TaskRow,
  Release,
  Validation,
} from "@/types/evolution";

export function EvaluationScope({
  scope,
}: {
  scope: EvolutionTask["evaluation_scope"];
}) {
  const e = useEvolutionText();
  if (!scope) return null;
  const {
    case_count: count,
    available_case_count: total,
    focus_case_count: focus,
  } = scope;
  const outside = total == null ? 0 : total - count;
  return (
    <Flex
      align="center"
      gap={10}
      wrap
      role="group"
      aria-label={e("rangeLabel")}
      className="text-sm"
    >
      <Typography.Text type="secondary">{e("rangeLabel")}</Typography.Text>
      <span>
        {total == null
          ? e("frozenCount", { count })
          : outside > 0
            ? e("frozenPartial", { count, total })
            : e("frozenAll", { count })}
      </span>
      {focus > 0 && <span>{e("frozenFocus", { count: focus })}</span>}
      {outside > 0 && (
        <Tag color="warning" title={e("notCoveredHint")}>
          {e("frozenOutside", { count: outside })}
        </Tag>
      )}
    </Flex>
  );
}

export function ReleaseInfo({
  release,
  source,
}: {
  release?: Release;
  source?: TaskRow["source_summary"];
}) {
  const access = useEvolutionAccess();
  const e = useEvolutionText();
  if (!release) return null;
  const skills = release.skill_ids?.length
    ? release.skill_ids
    : release.skill_id
      ? [release.skill_id]
      : [];
  const workbench =
    source?.workbench_version != null && !release.agent_version_no;
  const reason = release.reason;
  return (
    <Flex vertical gap={8}>
      {unboundSkill(release) && (
        <Alert
          showIcon
          type="warning"
          title={e("notBound")}
          description={
            reason &&
            e(
              reason === "WorkbenchConfigVersionConflict"
                ? "workbench_changed"
                : reason,
              { defaultValue: e("bindingFailed") }
            )
          }
        />
      )}
      <Space wrap>
        {release.published_by} {release.published_at}
        {release.workbench_version != null && (
          <Tag color="success">
            {e("workbench_mount")} · v{release.workbench_version}
          </Tag>
        )}
        {release.resource_versions?.map((item) => (
          <Tag key={item.kind + item.binding_id}>
            {e("group." + item.kind)} · {item.name} ·{" "}
            {item.previous_no && "v" + item.previous_no + " → "}v{item.version_no}
          </Tag>
        ))}
        {skills.map((id) => (
          <Tag key={id}>
            {e("group.skill")} #{id}
          </Tag>
        ))}
        {!!skills.length && access.skills && (
          <Link href="/resource-space?tab=skill&view=mine">{e("skills")}</Link>
        )}
        {workbench && access.workbench && source.conversation_id && (
          <Link href={"/workbench?conversation_id=" + source.conversation_id}>
            {e("openWorkbench")}
          </Link>
        )}
      </Space>
    </Flex>
  );
}

export function ValidationDetails({
  validation: v,
}: {
  validation?: Validation;
}) {
  const e = useEvolutionText();
  if (!v?.case_changes?.length && !v?.evidence?.length) return null;
  return (
    <Flex vertical gap={8}>
      {!!v?.case_changes?.length && (
        <Collapse
          size="small"
          items={[
            {
              key: "cases",
              label: e("caseScores"),
              children: v.case_changes.map((x) => (
                <div key={x.case_id}>
                  #{x.case_id} · {x.before ?? "—"} → {x.after ?? "—"}{" "}
                  <Tag>
                    {x.passed == null
                      ? "—"
                      : e(x.passed ? "passed" : "notPassed")}
                  </Tag>
                </div>
              )),
            },
          ]}
        />
      )}
      {!!v?.evidence?.length && (
        <Collapse
          items={[
            {
              key: "evidence",
              label: e("evidence"),
              children: <CaseEvidence rows={v.evidence} />,
            },
          ]}
        />
      )}
    </Flex>
  );
}

export function CaseEvidence({ rows }: { rows: ExecutionEvidence[] }) {
  const e = useEvolutionText();
  return (
    <Flex vertical gap={10}>
      {rows.map(({ case_id, execution_id, effects }) => (
        <div key={execution_id || case_id}>
          <strong>
            {e("caseNo")} #{case_id}
          </strong>
          {execution_id && (
            <Typography.Text className="ml-2" type="secondary">
              {e("executionNo")} · {execution_id}
            </Typography.Text>
          )}
          {effects?.map((effect, i) => (
            <Flex wrap align="center" key={i} gap={6} className="mt-1">
              <span>
                {e(effect.component)}{" "}
                {effect.binding_id && "#" + effect.binding_id} ·{" "}
                {effect.field_path}
              </span>
              {effect.script_calls?.map((call, index) => (
                <Tag
                  key={index}
                  color={call.success ? "success" : "error"}
                  title={call.sha256}
                >
                  {call.path} · {e(call.success ? "scriptRan" : "scriptFailed")}{" "}
                  · {call.sha256.slice(0, 12)}
                </Tag>
              ))}
              {effect.skill_read != null && (
                <Tag>{e(effect.skill_read ? "skillRead" : "skillNotRead")}</Tag>
              )}
              {effect.called != null && (
                <Tag>{e(effect.called ? "toolCalled" : "toolNotCalled")}</Tag>
              )}
              {effect.observed != null && (
                <Tag color={effect.observed ? "success" : "default"}>
                  {e(effect.observed ? "observed" : "notObserved")}
                </Tag>
              )}
              {!!effect.values?.length && (
                <span>
                  {e("actualValues")} · {effect.values.join(", ")}
                </span>
              )}
            </Flex>
          ))}
        </div>
      ))}
    </Flex>
  );
}
export function Report({ id }: { id?: number }) {
  const { evaluation } = useEvolutionAccess();
  const e = useEvolutionText();
  return evaluation && id && id > 0 ? (
    <Link href={"/evaluation/" + id}>
      {e("report")} #{id}
    </Link>
  ) : null;
}
function reasonLevel(reason: string) {
  if (validationPassed(reason)) return "success";
  return reason === "manual_validation" ? "info" : "warning";
}

export function passRate(
  stage: StageSummary,
  passed = stage.after_passed ?? stage.passed
) {
  return stage.total && passed != null
    ? Math.round((passed * 1000) / stage.total) / 10 + "%"
    : "—";
}

function StageMetrics({ stage }: { stage: StageSummary }) {
  const e = useEvolutionText();
  const {
    total,
    before_passed: before,
    score,
    improvements,
    regressions,
  } = stage;
  const after = stage.after_passed ?? stage.passed;
  const metric = (label: string, value: string | number, color?: string) => (
    <div>
      <div className="text-xs text-[var(--color-text-secondary)]">
        {e(label)}
      </div>
      <strong className="tabular-nums" style={{ color }}>
        {value}
      </strong>
    </div>
  );
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-[1.5fr_1.3fr_1fr_1fr_1fr]">
      {total != null && total > 0 && after != null && (
        <>
          {metric(
            "passRate",
            (before == null ? "" : passRate(stage, before) + " → ") +
              passRate(stage)
          )}
          {metric(
            "passedCases",
            (before == null ? "" : before + "/" + total + " → ") +
              after +
              "/" +
              total
          )}
        </>
      )}
      {improvements &&
        metric(
          "improvedCases",
          improvements.length,
          improvements.length ? "var(--color-success)" : undefined
        )}
      {regressions &&
        metric(
          "regressedCases",
          regressions.length,
          regressions.length ? "var(--color-error)" : undefined
        )}
      {score != null && metric("candidateMean", Number(score.toFixed(4)))}
    </div>
  );
}

export function Verification({
  overview,
  validation: v,
  candidateStatus,
  reason,
  reportId,
}: {
  overview?: boolean;
  validation?: Validation;
  candidateStatus?: string;
  reason?: string;
  reportId?: number;
}) {
  const e = useEvolutionText();
  // A staged report repeats its final stage in the top-level summary.
  const stages: [string, StageSummary][] = [];
  if (v?.full) stages.push(["full_eval", v.full]);
  if (v?.target) stages.push(["target_eval", v.target]);
  if (v?.joint) stages.push(["joint", v.joint]);
  if (
    !stages.length &&
    v &&
    (v.total != null || v.score != null || v.report_evaluation_id)
  )
    stages.push(["validation", v]);
  const declined = reviewRejected(candidateStatus, v?.reason);
  const reasons = new Set([v?.reason, reason]);
  const extraReport =
    reportId &&
    (!overview || reportId !== v?.baseline?.report_evaluation_id) &&
    !stages.some(([, s]) => s.report_evaluation_id === reportId);
  if (!stages.length && !v?.reason && !reason && !reportId) return null;
  const stage = (s: StageSummary, label: string) => (
    <Flex
      key={label}
      vertical
      gap={10}
      role="group"
      aria-label={e(label)}
      className="rounded-lg border border-[var(--color-border)] !p-3"
    >
      <Flex justify="space-between" align="center" wrap gap={8}>
        <Space wrap>
          <strong>{e(label)}</strong>
          {s.before_passed != null &&
            (s.after_passed ?? s.passed) != null &&
            !!s.total && (
              <Typography.Text type="secondary" className="text-xs">
                {e("comparisonVersion")} → {e("candidate")}
              </Typography.Text>
            )}
        </Space>
        <Report id={s.report_evaluation_id} />
      </Flex>
      <StageMetrics stage={s} />
      {s.reason && !reasons.has(s.reason) && <span>{e(s.reason)}</span>}
      {s.process?.map((metric) => (
        <Flex
          key={metric.evaluator_id}
          wrap
          gap={8}
          className="w-full text-body-1"
        >
          <strong>{metric.name}</strong>
          {Object.entries(metric.counts).map(([key, [before, after]]) => (
            <span key={key}>
              {e(key)} {before} → {after}
            </span>
          ))}
        </Flex>
      ))}
    </Flex>
  );
  return (
    <Flex vertical gap={6}>
      {!!v?.missing_groups?.length && (
        <Typography.Text type="warning">
          {e("missingGroups")} · {v.missing_groups.map((k) => e(k)).join(" / ")}
        </Typography.Text>
      )}
      {declined ? (
        <Alert
          type="info"
          showIcon
          title={e("reviewRejectedAfterPass")}
          description={reason}
        />
      ) : (
        [...reasons].map(
          (key) =>
            key && (
              <Alert
                key={key}
                showIcon
                type={reasonLevel(key)}
                title={e(key)}
              />
            )
        )
      )}
      {overview && v && stages.length ? (
        <OptimizationResults validation={v} />
      ) : (
        stages.map(([key, value]) => stage(value, key))
      )}
      {extraReport && <Report id={reportId} />}
    </Flex>
  );
}
export function Readable({ value }: { value: unknown }) {
  if (value == null || value === "") return <>—</>;
  if (Array.isArray(value))
    return (
      <>
        {value.map((v, i) => (
          <div key={i}>
            <Readable value={v} />
          </div>
        ))}
      </>
    );
  if (typeof value === "object")
    return (
      <Descriptions
        size="small"
        column={1}
        items={Object.entries(value).map(([key, item]) => ({
          key,
          label: key,
          children: <Readable value={item} />,
        }))}
      />
    );
  return (
    <span className="whitespace-pre-wrap [overflow-wrap:anywhere]">
      {String(value)}
    </span>
  );
}

function VersionValue({
  value,
  other,
  side,
}: {
  value?: FieldValue;
  other?: FieldValue;
  side: "old" | "new";
}) {
  const e = useEvolutionText();
  if (value === undefined)
    return (
      <Typography.Text type="secondary">{e("restricted")}</Typography.Text>
    );
  if (value === null)
    return (
      <Typography.Text type="secondary">{e("notCreated")}</Typography.Text>
    );
  if (typeof value === "object")
    return (
      <Flex vertical gap={6}>
        <strong>{value.name}</strong>
        <span>{value.description}</span>
        <Readable value={value.content} />
        {Object.entries(value.files ?? {}).map(([path, code]) => (
          <div key={path}>
            <strong>{path}</strong>
            <pre className="overflow-auto whitespace-pre">{code}</pre>
          </div>
        ))}
      </Flex>
    );
  const text = String(value);
  const base = typeof other === "string" ? other : "";
  let start = 0,
    end = 0;
  while (
    start < Math.min(text.length, base.length) &&
    text[start] === base[start]
  )
    start++;
  while (
    end < Math.min(text.length, base.length) - start &&
    text.at(-end - 1) === base.at(-end - 1)
  )
    end++;
  return (
    <span className="whitespace-pre-wrap [overflow-wrap:anywhere]">
      {text.slice(0, start)}
      <mark
        className={
          side === "new"
            ? "bg-[var(--color-success-subtler)] text-[var(--color-success-bold)]"
            : "bg-[var(--color-error-subtler)] text-[var(--color-error)]"
        }
      >
        {text.slice(start, text.length - end)}
      </mark>
      {end > 0 && text.slice(-end)}
    </span>
  );
}
export function Diff({
  changes,
  left,
  right,
}: {
  changes: Change[];
  left: string;
  right: string;
}) {
  const e = useEvolutionText();
  if (!changes.length)
    return <Typography.Text type="secondary">{e("noChange")}</Typography.Text>;
  return (
    <Flex vertical gap={12}>
      {changes.map((d) => {
        return (
          <Card
            size="small"
            key={changeKey(d)}
            title={
              <Space>
                <span>{e(d.component)}</span>
                <Typography.Text type="secondary">
                  {d.name} {d.binding_id && "#" + d.binding_id}
                </Typography.Text>
              </Space>
            }
            extra={
              <Space>
                <Typography.Text type="secondary" className="text-xs">
                  {d.field_path}
                </Typography.Text>
              </Space>
            }
          >
            <ChangeComparison change={d} left={left} right={right} />
          </Card>
        );
      })}
    </Flex>
  );
}

export function ChangeComparison({
  change: d,
  left,
  right,
}: {
  change: Change;
  left: string;
  right: string;
}) {
  return d.component === "new_skill" && d.before == null ? (
    <VersionValue
      value={d.restricted ? undefined : d.after}
      other={d.before}
      side="new"
    />
  ) : (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
      <div className="min-w-0">
        <div className="mb-2 text-xs text-[var(--color-text-secondary)]">
          {left}
        </div>
        <VersionValue
          value={d.restricted ? undefined : d.before}
          other={d.after}
          side="old"
        />
      </div>
      <div className="min-w-0 border-[var(--color-border)] md:border-l md:pl-4">
        <div className="mb-2 text-xs text-[var(--color-text-secondary)]">
          {right}
        </div>
        <VersionValue
          value={d.restricted ? undefined : d.after}
          other={d.before}
          side="new"
        />
      </div>
    </div>
  );
}
