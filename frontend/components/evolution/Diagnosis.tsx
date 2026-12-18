// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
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
  Select,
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
import { trajectoryService } from "@/services/trajectoryService";
import type {
  StartValues,
  DiagnosisSource,
  StepReference,
  DiagnosisReport,
} from "@/types/evolution";
import { StartTask } from "./StartTask";
import { evolutionService } from "@/services/evolutionService";

function sourceName(source: DiagnosisSource) {
  if ("agent_evaluation_id" in source)
    return (
      "#" +
      source.agent_evaluation_id +
      " / #" +
      source.agent_evaluation_case_id
    );
  return (
    "#" +
    source.conversation_id +
    " / " +
    ("trajectory_id" in source
      ? source.trajectory_id
      : "#" + source.assistant_message_id)
  );
}

function TracePicker() {
  const t = useEvolutionText();
  const { scope } = useEvolutionAccess();
  const { sources, select, loading } = useDiagnosis();
  const [kind, setKind] = useState<"execution" | "conversation">("execution");
  const [opened, setOpened] = useState(false);
  const [conversation, setConversation] = useState("");
  const records = useQuery({
    queryKey: ["diagnosisSources", ...scope, kind, conversation],
    enabled: opened,
    queryFn: ({ signal }) =>
      trajectoryService.records(
        {
          view: kind,
          include_replies: kind === "conversation",
          page: 1,
          page_size: 50,
          conversation_id: conversation || undefined,
          tenant_id: scope[0],
        },
        signal
      ),
    gcTime: 0,
    retry: false,
  });
  const options = (records.data?.items ?? [])
    .flatMap((row) => {
      const label =
        row.root_agent_name ??
        row.conversation_title ??
        "#" + row.conversation_id;
      if (kind === "conversation")
        return (row.matched_replies ?? []).map((r) => ({
          source: r.source as DiagnosisSource,
          label:
            label +
            " · v" +
            (r.agent_version_no ?? "?") +
            " · " +
            r.question_preview,
        }));
      return row.trajectory_id
        ? [
            {
              source: {
                conversation_id: Number(row.conversation_id),
                trajectory_id: row.trajectory_id,
              } as DiagnosisSource,
              label:
                label +
                " · v" +
                (row.root_agent_version_no ?? "?") +
                " · " +
                (row.started_at ?? "") +
                " · " +
                t(
                  row.coverage?.complete
                    ? "diagnosis.complete"
                    : "diagnosis.incomplete_capture"
                ),
            },
          ]
        : [];
    })
    .filter(
      (o) => !sources.some((s) => sourceName(s) === sourceName(o.source))
    );
  return (
    <Flex wrap gap="small">
      <Select
        disabled={loading}
        value={kind}
        onChange={setKind}
        options={["execution", "conversation"].map((value) => ({
          value,
          label: t("diagnosis." + value),
        }))}
      />
      <Input
        className="!w-40"
        placeholder={t("diagnosis.filter")}
        value={conversation}
        onChange={(e) => setConversation(e.target.value.replace(/\D/g, ""))}
      />
      <Select
        className="min-w-64 flex-1"
        disabled={loading}
        placeholder={t("diagnosis.pick")}
        value={null}
        onOpenChange={setOpened}
        loading={records.isFetching}
        showSearch
        optionFilterProp="label"
        notFoundContent={
          records.isError ? t("diagnosis.unavailable") : undefined
        }
        options={options.map(({ source, label }, value) => ({
          value,
          label: sourceName(source) + " · " + label,
        }))}
        onChange={(i) => select([...sources, options[Number(i)].source])}
      />
    </Flex>
  );
}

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

export function Step({
  reference,
  close,
}: {
  reference: StepReference;
  close: () => void;
}) {
  const access = useEvolutionAccess();
  const t = useEvolutionText();
  const { data, isError, isLoading } = useQuery({
    queryKey: ["diagnosisStep", ...access.scope, reference],
    enabled: access.observe,
    gcTime: 0,
    retry: false,
    queryFn: async ({ signal }) => {
      const page = await trajectoryService.snapshot(
        {
          conversation_id: String(reference.conversation_id),
          trajectory_id: reference.trajectory_id!,
        },
        { node_id: reference.node_id },
        signal
      );
      const node = page.nodes.find(
        (n) =>
          n.id === reference.node_id &&
          n.source.trace_id === reference.trace_id &&
          n.source.span_id === reference.span_id
      );
      if (!node) throw new Error("step_unavailable");
      return node;
    },
  });
  return (
    <Drawer
      open
      width={560}
      onClose={close}
      title={t("diagnosis.evidence")}
      loading={isLoading}
    >
      {isError && <Alert type="warning" message={t("diagnosis.unavailable")} />}
      {data && (
        <>
          <Typography.Title level={5}>
            {data.name} · {data.status}
          </Typography.Title>
          <Typography.Text copyable>{data.id}</Typography.Text>
          {["input", "output"].map((k) => {
            const body = k === "input" ? data.input : data.output;
            return (
              <Card
                key={k}
                className="mt-4"
                title={t("diagnosis." + k)}
                size="small"
              >
                <pre className="whitespace-pre-wrap break-all">
                  {body.text ?? body.preview ?? body.availability}
                </pre>
                {!body.complete && (
                  <Tag>{t("diagnosis.incomplete_capture")}</Tag>
                )}
              </Card>
            );
          })}
        </>
      )}
    </Drawer>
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
  const access = useEvolutionAccess();
  const t = useEvolutionText();
  const [step, setStep] = useState<StepReference>();
  const evaluation = state.sources.some((s) => "agent_evaluation_id" in s);
  return (
    <Flex vertical gap="middle">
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
          {access.observe && !evaluation && <TracePicker />}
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
                  state.select(state.sources.filter((_, j) => j !== i))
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
      {state.report && step?.agent_evaluation_id && access.evaluation && (
        <CaseEvidence reference={step} close={() => setStep(undefined)} />
      )}
      {state.report && step?.trajectory_id && access.observe && (
        <Step reference={step} close={() => setStep(undefined)} />
      )}
    </Flex>
  );
}
