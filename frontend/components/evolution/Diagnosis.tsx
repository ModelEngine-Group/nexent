// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { lazy, Suspense, useState } from "react";
import { useRouter } from "next/navigation";
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Collapse,
  Descriptions,
  Drawer,
  Flex,
  Input,
  Space,
  Tag,
  Typography,
} from "antd";
import { useQuery } from "@tanstack/react-query";
import {
  useEvolutionAccess,
  useEvolutionText,
} from "@/hooks/evolution/useEvolution";
import { useDiagnosis } from "@/hooks/evolution/diagnosis";
import { TracePicker, sourceName } from "./TracePicker";
import type {
  StartValues,
  DiagnosisSource,
  StepReference,
  DiagnosisReport,
} from "@/types/evolution";
import { StartTask } from "./StartTask";
import { evolutionService } from "@/services/evolutionService";

function CaseEvidence({
  reference,
  close,
}: {
  reference: StepReference;
  close: () => void;
}) {
  const { scope } = useEvolutionAccess();
  const t = useEvolutionText();
  const { data, isLoading, isError } = useQuery({
    queryKey: ["diagnosisCase", ...scope, reference],
    gcTime: 0,
    retry: false,
    queryFn: ({ signal }) =>
      evolutionService.diagnosisCase(
        reference.agent_evaluation_id!,
        reference.agent_evaluation_case_id!,
        signal
      ),
  });
  return (
    <Drawer
      open
      onClose={close}
      loading={isLoading}
      title={
        t("diagnosis.caseLabel") + " #" + reference.agent_evaluation_case_id
      }
    >
      {isError && <Alert type="warning" message={t("diagnosis.unavailable")} />}
      {data && (
        <Descriptions column={1}>
          <Descriptions.Item label={t("diagnosis.input")}>
            {data.inputs.query}
          </Descriptions.Item>
          <Descriptions.Item label={t("diagnosis.output")}>
            {data.predict?.answer}
          </Descriptions.Item>
          <Descriptions.Item label={t("diagnosis.evidence")}>
            <pre className="whitespace-pre-wrap break-all">
              {JSON.stringify(data.score)}
              {"\n"}
              {data.reason}
            </pre>
          </Descriptions.Item>
        </Descriptions>
      )}
    </Drawer>
  );
}

const OriginalStep = lazy(async () => ({
  default: (await import("@/app/observability/page")).EvidenceStep,
}));

export function Step(props: { reference: StepReference; close: () => void }) {
  return (
    <Suspense fallback={null}>
      <OriginalStep {...props} />
    </Suspense>
  );
}

export function DiagnosisResults({
  report,
  selected,
  onSelect,
  onLocate,
}: {
  report: DiagnosisReport;
  selected: string[];
  onSelect: (ids: string[]) => void;
  onLocate: (ref: StepReference) => void;
}) {
  const t = useEvolutionText();
  const access = useEvolutionAccess();
  const label = (key: string) => t("diagnosis." + key);
  const issues = report.items.flatMap((item) => item.findings);
  function links(refs: StepReference[]) {
    return refs.map((ref, i) => (
      <Button
        key={i}
        type="link"
        size="small"
        disabled={ref.trajectory_id ? !access.observe : !access.evaluation}
        onClick={() => onLocate(ref)}
      >
        {ref.conversation_id && "#" + ref.conversation_id + " · "}
        {ref.name ?? label("caseLabel")} ·{" "}
        {ref.node_id ?? ref.agent_evaluation_case_id}{" "}
        {ref.recovered_by && label("recovered") + " " + ref.recovered_by}
      </Button>
    ));
  }
  return (
    <Flex vertical gap="middle">
      <Flex wrap gap="small">
        {Object.entries(report.counts).map(([k, v]) => (
          <Tag key={k}>
            {label(k)} {v}
          </Tag>
        ))}
        {report.model_calls != null && (
          <Tag>
            {label("investigationCalls")} {report.model_calls}
          </Tag>
        )}
        <Tag color="blue">
          {label("selected")} {selected.length}
        </Tag>
      </Flex>
      {report.groups.length > 0 && (
        <Collapse
          items={report.groups.map((group, index) => ({
            key: index,
            label: (
              <Space wrap>
                <strong>
                  #{group.agent_id ?? "?"} · v{group.agent_version_no ?? "?"}
                </strong>
                {group.cause}
                <Tag>
                  {label("affected")} {group.affected}
                </Tag>
                {!!group.failed && (
                  <Tag color="error">
                    {label("failed")} {group.failed}
                  </Tag>
                )}
                {!!group.insufficient_evidence && (
                  <Tag>
                    {label("insufficient_evidence")}{" "}
                    {group.insufficient_evidence}
                  </Tag>
                )}
              </Space>
            ),
            children: issues
              .filter((issue) => group.finding_ids.includes(issue.id))
              .map((issue) => (
                <Card
                  key={issue.id}
                  size="small"
                  className="mb-2"
                  title={
                    <Checkbox
                      checked={selected.includes(issue.id)}
                      onChange={(e) =>
                        onSelect(
                          e.target.checked
                            ? [...selected, issue.id]
                            : selected.filter((i) => i !== issue.id)
                        )
                      }
                    >
                      {issue.phenomenon}
                    </Checkbox>
                  }
                >
                  <Descriptions column={1} size="small">
                    {(
                      [
                        "impact",
                        "cause",
                        "alternative",
                        "expected",
                        "verification",
                        "owner",
                        "suggestion",
                      ] as const
                    ).map(
                      (k) =>
                        issue[k] && (
                          <Descriptions.Item key={k} label={label(k)}>
                            {issue[k]}
                          </Descriptions.Item>
                        )
                    )}
                    <Descriptions.Item label={label("evidence")}>
                      {links(issue.evidence)}
                    </Descriptions.Item>
                    {!!issue.counterevidence.length && (
                      <Descriptions.Item label={label("counterevidence")}>
                        {links(issue.counterevidence)}
                      </Descriptions.Item>
                    )}
                    {!!issue.missing.length && (
                      <Descriptions.Item label={label("missing")}>
                        {issue.missing
                          .map((m) =>
                            m === "effective_configuration" ||
                            m === "execution_steps"
                              ? label(m)
                              : m
                          )
                          .join(", ")}
                      </Descriptions.Item>
                    )}
                  </Descriptions>
                </Card>
              )),
          }))}
        />
      )}
      {report.items.map((item, i) => (
        <Card size="small" key={i}>
          <Flex gap="small" wrap>
            <Typography.Text strong>{sourceName(item.source)}</Typography.Text>
            <Tag
              color={
                item.status === "failed"
                  ? "error"
                  : item.status === "findings"
                    ? "warning"
                    : "default"
              }
            >
              {label(item.status)}
            </Tag>
            {item.missing.map((m) => (
              <Typography.Text key={m}>
                {[
                  "evaluation_material",
                  "execution_steps",
                  "incomplete_capture",
                  "analysis_failed",
                  "source_unavailable",
                ].includes(m)
                  ? label(m)
                  : m}
              </Typography.Text>
            ))}
          </Flex>
          {item.process && (
            <Flex vertical gap={4}>
              <Typography.Text copyable>
                {item.process.execution_id}
              </Typography.Text>
              {item.process.steps.map((step) => (
                <Space key={step.order}>
                  <span>
                    {step.order}. {step.name}
                  </span>
                  {step.success === false && (
                    <Tag color="error">{label("failed")}</Tag>
                  )}
                  {step.parameters_changed && (
                    <Tag>{label("parametersChanged")}</Tag>
                  )}
                  {step.result_changed && <Tag>{label("resultChanged")}</Tag>}
                </Space>
              ))}
            </Flex>
          )}
          {item.segments?.map((s) => (
            <div key={s.trajectory_id}>
              #{s.agent_id ?? "?"} · v{s.agent_version_no ?? "?"} ·{" "}
              {s.trajectory_id} ·{" "}
              {label(s.complete ? "complete" : "incomplete_capture")}
            </div>
          ))}
          {item.statistics && (
            <Flex className="mt-2" wrap gap="small">
              {Object.entries(item.statistics).map(([k, v]) => (
                <Tag key={k}>
                  {label(k)} {v ?? "?"}
                </Tag>
              ))}
              <Tag>
                {label("investigationCalls")} {item.model_calls}
              </Tag>
            </Flex>
          )}
        </Card>
      ))}
    </Flex>
  );
}

function selectedTrace(
  report: DiagnosisReport,
  selected: string[],
  objective: string
): StartValues {
  const refs = (items: StepReference[]) =>
    items.map(({ trajectory_id, node_id, span_id, trace_id }) => ({
      trajectory_id,
      node_id,
      span_id,
      trace_id,
    }));
  const trace_sources: DiagnosisSource[] = [];
  const versions = new Map<
    string,
    { agent_id: number; agent_version_no: number }
  >();
  const issues = report.items.flatMap((item) => {
    const chosen = item.findings.filter((issue) => selected.includes(issue.id));
    if (!chosen.length) return [];
    trace_sources.push(item.source);
    for (const s of item.segments ?? []) {
      if (Number(s.agent_id) > 0 && s.agent_version_no)
        versions.set(s.agent_id + "/" + s.agent_version_no, {
          agent_id: Number(s.agent_id),
          agent_version_no: s.agent_version_no,
        });
    }
    return chosen.map(
      ({ cause, expected, verification, evidence, counterevidence }) => ({
        cause,
        expected,
        verification,
        evidence: refs(evidence),
        counterevidence: refs(counterevidence),
      })
    );
  });
  return {
    trace_sources,
    issues,
    objective,
    title: issues[0]?.cause.slice(0, 100),
    ...(versions.size === 1 ? [...versions.values()][0] : {}),
  };
}
export function Diagnosis() {
  const [seed, launch] = useState<StartValues>();
  const state = useDiagnosis();
  const router = useRouter();
  const access = useEvolutionAccess();
  const t = useEvolutionText();
  const [step, setStep] = useState<StepReference>();
  const evaluation = state.sources.some((s) => "agent_evaluation_id" in s);
  return (
    <Flex vertical gap="middle">
      {state.origin && access.observe && (
        <div>
          <Button onClick={() => router.push("/observability")}>
            {t("returnList")}
          </Button>
        </div>
      )}
      <Card
        title={t("diagnosis.sources") + " (" + state.sources.length + ")"}
        extra={
          !!state.sources.length && (
            <Button
              type="text"
              onClick={() => {
                setStep(undefined);
                state.select([]);
              }}
            >
              {t("diagnosis.close")}
            </Button>
          )
        }
      >
        <Flex vertical gap="middle">
          {access.observe && !evaluation && (
            <TracePicker
              sources={state.sources}
              select={(sources) => state.select(sources, state.origin)}
              loading={state.loading}
            />
          )}
          {!state.sources.length && (
            <Typography.Text type="secondary">
              {t("diagnosis.hint")}
            </Typography.Text>
          )}
          <Flex wrap gap="small">
            {state.sources.map((source, i) => (
              <Tag
                key={sourceName(source)}
                closable
                onClose={() =>
                  state.select(
                    state.sources.filter((_, j) => j !== i),
                    state.origin
                  )
                }
              >
                {sourceName(source)}
              </Tag>
            ))}
          </Flex>
          <Input.TextArea
            value={state.objective}
            disabled={state.loading}
            onChange={(e) => state.edit({ objective: e.target.value })}
            maxLength={2000}
            rows={2}
            placeholder={t("diagnosis.objective")}
          />
          <Flex align="center" gap="middle" wrap>
            <Button
              type="primary"
              disabled={!state.sources.length}
              loading={state.loading}
              onClick={() => {
                setStep(undefined);
                void state.start();
              }}
            >
              {t("diagnosis.start")}
            </Button>
            {!evaluation && (
              <Checkbox
                disabled={state.sources.length !== 1 || state.loading}
                checked={state.deep}
                onChange={(e) => state.edit({ deep: e.target.checked })}
              >
                {t("diagnosis.deep")}
              </Checkbox>
            )}
            <Typography.Text type="secondary">
              {t("diagnosis.independent")}
            </Typography.Text>
          </Flex>
        </Flex>
      </Card>
      {state.error && (
        <Alert type="error" showIcon message={t("diagnosis.unavailable")} />
      )}
      {state.report && (
        <DiagnosisResults
          report={state.report}
          selected={state.selected}
          onSelect={(selected) => state.edit({ selected })}
          onLocate={setStep}
        />
      )}
      {access.center && state.report && !evaluation && (
        <>
          <Button
            type="primary"
            disabled={state.loading || !state.selected.length}
            onClick={() =>
              launch(
                selectedTrace(state.report!, state.selected, state.objective)
              )
            }
          >
            {t("traceStart")}
          </Button>
          {seed && <StartTask seed={seed} onClose={() => launch(undefined)} />}
        </>
      )}
      {state.report && step?.trajectory_id && access.observe && (
        <Step reference={step} close={() => setStep(undefined)} />
      )}
      {state.report && step?.agent_evaluation_id && access.evaluation && (
        <CaseEvidence reference={step} close={() => setStep(undefined)} />
      )}
    </Flex>
  );
}
