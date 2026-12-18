// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Alert, Button, Drawer, Empty, Flex, Spin, Collapse, Tag } from "antd";
import {
  useEvolutionAccess,
  useEvolutionText,
  useTask,
  useCandidate,
  useEvolutionError,
} from "@/hooks/evolution/useEvolution";
import { useState } from "react";
import { Step } from "./Diagnosis";
import type {
  Change,
  EvolutionAttempt,
  StepReference,
  StageSummary,
} from "@/types/evolution";
import { artifactKey, changeKey } from "@/lib/evolution";
import { CandidateActions } from "./CandidateActions";
import {
  Diff,
  CaseEvidence,
  Verification,
  ReleaseInfo,
  EvaluationScope,
  Readable,
} from "./Evidence";

interface ArtifactProps {
  id: number;
  candidateId?: number;
  resumeSet?: number;
  initialKey?: string;
  onClose: () => void;
}

function passRate(stage: StageSummary) {
  const passed = stage.after_passed ?? stage.passed;
  return stage.total && passed != null
    ? Math.round((passed * 1000) / stage.total) / 10 + "%"
    : "—";
}

function Basis({ origin }: { origin: EvolutionAttempt }) {
  const e = useEvolutionText();
  const access = useEvolutionAccess();
  const [step, show] = useState<StepReference>();
  if (origin.operation !== "trace_first" || !Array.isArray(origin.evidence))
    return <Readable value={origin.evidence} />;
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

export function Artifacts(props: ArtifactProps) {
  const task = useTask(props.id);
  const e = useEvolutionText();
  const fail = useEvolutionError();
  const t = task.error ? undefined : task.data;
  const id = t?.display_candidate_id ?? undefined;
  const candidate = useCandidate(id, t);
  const c =
    id &&
    candidate.data?.candidate_id === id &&
    candidate.data.task_id === props.id &&
    !candidate.error
      ? candidate.data
      : undefined;
  const error = task.error || candidate.error;
  const label =
    "C" + (t?.attempts.find((a) => a.candidate_id === id)?.attempt_no ?? id);
  const groups = new Map<string, Change[]>();
  for (const d of c?.cumulative_diff ?? []) {
    const key = artifactKey(d);
    groups.set(key, [...(groups.get(key) ?? []), d]);
  }
  const v = c?.validation;
  return (
    <Drawer
      open
      closable={false}
      extra={<Button onClick={props.onClose}>{e("close")}</Button>}
      size={1060}
      title={e("artifacts") + (t ? " · " + t.title : "")}
      onClose={props.onClose}
      footer={
        t &&
        c && (
          <Flex justify="space-between" align="center" wrap>
            <span>
              {t.agent_name ?? "#" + t.agent_id} · v
              {t.base_version ?? t.agent_version_no ?? "—"} → {label}
            </span>
            <CandidateActions
              key={id}
              task={t}
              candidate={c}
              label={label}
              resumeSet={props.candidateId === id ? props.resumeSet : undefined}
            />
          </Flex>
        )
      }
    >
      {error ? (
        <Alert
          type="error"
          title={fail(error)}
          action={
            <Button
              onClick={() =>
                task.error ? task.refetch() : candidate.refetch()
              }
            >
              {e("load")}
            </Button>
          }
        />
      ) : task.isPending || candidate.isLoading ? (
        <Spin />
      ) : !t || !c ? (
        <Empty description={e("noChange")} />
      ) : (
        <Flex vertical gap={16}>
          <Flex align="center" wrap gap={12}>
            <Tag>{e(t.display_status)}</Tag>
            {t.consumed_runs != null && (
              <span>
                {e("consumedRuns")} {t.consumed_runs}
              </span>
            )}
            {t.objective && <span>{t.objective}</span>}
          </Flex>
          <EvaluationScope scope={t.evaluation_scope} />
          {v?.target && !v.full && (
            <Alert type="info" title={e("partialValidation")} />
          )}
          {c.approved_target && (
            <strong>
              {e("approvalTarget")} · {e(c.approved_target.kind)} #
              {c.approved_target.agent_id ?? c.approved_target.conversation_id}
            </strong>
          )}
          {t.validation_missing?.map((k) => (
            <Alert type="info" key={k} title={e(k)} />
          ))}
          <Verification
            validation={v}
            candidateStatus={c.status}
            reason={c.reason}
          />
          {v?.full && v.baseline && v.from_baseline && (
            <Flex vertical gap={6}>
              <strong>
                {e("baseline")} → {e("after")} · {v.baseline.score ?? "—"} →{" "}
                {v.from_baseline.score ?? "—"}
              </strong>
              <span>
                {v.baseline.after_passed ?? "—"} →{" "}
                {v.from_baseline.after_passed ?? "—"} /{" "}
                {v.from_baseline.total ?? "—"} · {e("passRate")}{" "}
                {passRate(v.baseline)} → {passRate(v.from_baseline)} ·{" "}
                {e("improvements")}{" "}
                {v.from_baseline.improvements?.length ?? "—"} ·{" "}
                {e("regressions")} {v.from_baseline.regressions?.length ?? "—"}
              </span>
              {!!v.case_changes?.length && (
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
            </Flex>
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
          <ReleaseInfo
            release={c.release ?? t.release}
            source={t.source_summary}
          />
          <Collapse
            key={id}
            defaultActiveKey={
              props.initialKey && groups.has(props.initialKey)
                ? [props.initialKey]
                : Array.from(groups.keys())
            }
            items={Array.from(groups, ([key, changes]) => ({
              key,
              label: [
                e("group." + key.split(":")[0]),
                changes[0].name,
                changes[0].binding_id && "#" + changes[0].binding_id,
              ]
                .filter(Boolean)
                .join(" · "),
              children: changes.map((d) => (
                <Flex key={changeKey(d)} vertical gap={8}>
                  {d.origin && !d.restricted && (
                    <div>
                      <strong>
                        {e("history")} #{d.origin.attempt_no}
                      </strong>{" "}
                      · {d.origin.rationale} {d.origin.expected_behavior}
                      {d.origin.recommended_action && (
                        <div>
                          {e("recommendation")} · {d.origin.recommended_action}
                        </div>
                      )}
                      <Basis origin={d.origin} />
                    </div>
                  )}
                  <Diff changes={[d]} left={e("before")} right={e("after")} />
                </Flex>
              )),
            }))}
          />
        </Flex>
      )}
    </Drawer>
  );
}
