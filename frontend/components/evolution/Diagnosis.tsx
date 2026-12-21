// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { lazy, Suspense, useState, useEffect, useRef } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Descriptions,
  Drawer,
  Flex,
  Input,
  Dropdown,
  Spin,
  Space,
  Tag,
  Typography,
} from "antd";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  useEvolutionAccess,
  useEvolutionText,
} from "@/hooks/evolution/useEvolution";
import { useDiagnosis } from "@/hooks/evolution/diagnosis";
import { sourceName } from "./TracePicker";
import type {
  StartValues,
  DiagnosisFinding,
  StepReference,
  DiagnosisReport,
} from "@/types/evolution";
import { problems, readable, selectedSeed } from "@/lib/diagnosis";
import { DiagnosisHistory } from "./DiagnosisHistory";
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
      {isError && <Alert type="warning" title={t("diagnosis.unavailable")} />}
      {data && (
        <Descriptions column={1}>
          <Descriptions.Item label={t("diagnosis.input")}>
            {readable(data.inputs.query)}
          </Descriptions.Item>
          <Descriptions.Item label={t("diagnosis.output")}>
            {readable(data.predict?.answer)}
          </Descriptions.Item>
          <Descriptions.Item label={t("diagnosis.evidence")}>
            <pre className="whitespace-pre-wrap break-all">
              {readable(data.score)}
              {"\n"}
              {readable(data.reason)}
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

type Item = DiagnosisReport["items"][number];
function Source({
  item,
  index,
  title,
  locate,
}: {
  item: Item;
  index: number;
  title?: string;
  locate: (ref: StepReference) => void;
}) {
  const t = useEvolutionText();
  const label = (key: string) => t("diagnosis." + key);
  const access = useEvolutionAccess();
  const evaluation = "agent_evaluation_id" in item.source;
  return (
    <div className="min-w-0 break-words rounded-base border border-[var(--color-border)] p-3">
      <Flex wrap gap="small" align="center">
        <strong>
          {title ||
            item.title ||
            (evaluation ? label("caseLabel") : label("session")) +
              " " +
              (index + 1)}
        </strong>
        <Tag>{label(item.status)}</Tag>
        {item.missing.map((m) => (
          <Typography.Text key={m}>
            {[
              "evaluation_material",
              "execution_steps",
              "incomplete_capture",
              "analysis_failed",
              "invalid_conclusion",
              "inconsistent_conclusion",
              "invalid_inspection",
              "unknown_configuration",
              "unknown_evidence",
              "missing_evidence_required",
              "source_unavailable",
            ].includes(m)
              ? label(m)
              : m}
          </Typography.Text>
        ))}
      </Flex>
      {item.findings.length > 0 && (
        <details id={"diagnosis-record-" + index} className="mt-2">
          <summary className="cursor-pointer text-[var(--color-brand)]">
            {label("original")}
          </summary>
          {item.question && (
            <p>
              {label("input")} · {readable(item.question)}
            </p>
          )}
          {item.answer && (
            <p>
              {label("output")} · {readable(item.answer)}
            </p>
          )}
          {item.findings.flatMap((issue) =>
            [issue.evidence, issue.counterevidence].map((refs, k) =>
              refs.map((ref, i) => (
                <Button
                  key={[issue.id, k, i].join("-")}
                  size="small"
                  type="link"
                  disabled={evaluation ? !access.evaluation : !access.observe}
                  onClick={() => locate(ref)}
                >
                  {label(k ? "counterevidence" : "evidence")} ·{" "}
                  {ref.name || label("caseLabel")} {i + 1}{" "}
                  {ref.recovered_by && label("recovered")}
                </Button>
              ))
            )
          )}
        </details>
      )}
      <details className="mt-2">
        <summary className="cursor-pointer text-[var(--color-text-secondary)]">
          {label("details")}
        </summary>
        <div>{sourceName(item.source)}</div>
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
      </details>
    </div>
  );
}

function summary(issue: DiagnosisFinding, item: Item, zh: boolean) {
  const original = readable(issue.phenomenon);
  if (
    zh &&
    !/[一-龥]/.test(original) &&
    /[a-z]{4}/i.test(original) &&
    item.question &&
    /[一-龥]/.test(item.question)
  )
    return readable(item.question);
  return original;
}

export function DiagnosisResults({
  report,
  selected,
  onSelect,
  onLocate,
  titles,
  onLaunch,
}: {
  report: DiagnosisReport;
  selected: string[];
  onSelect: (ids: string[]) => void;
  onLocate: (ref: StepReference) => void;
  titles?: Map<string, string>;
  onLaunch: (seed: StartValues, titles: string[]) => void;
}) {
  const access = useEvolutionAccess();
  const t = useEvolutionText();
  const label = (key: string) => t("diagnosis." + key);
  const state = useDiagnosis();
  const zh = access.locale === "zh";
  const all = problems(report);
  const chosen = all.filter((g) => g.ids.some((id) => selected.includes(id)));
  const target = chosen[0]?.target;
  const records = new Set(chosen.flatMap((g) => g.items));
  const selectedTitles = chosen.map((g) => summary(g.issue, g.items[0], zh));
  const firstClause = selectedTitles[0]?.split(/[，。；,;\n]/, 1)[0] || "";
  const shortTitle =
    firstClause.length > 32 ? firstClause.slice(0, 31) + "…" : firstClause;
  const editable = all.filter((g) => !g.issue.blocked && access.center);
  const targets = [...new Set(editable.map((g) => g.target))];
  function selectAll(key: string) {
    const ids = editable.filter((g) => g.target === key).flatMap((g) => g.ids);
    onSelect(ids.every((id) => selected.includes(id)) ? [] : ids);
  }
  const data = report.items;
  function sourceButton(item: Item, title?: string) {
    const id = "diagnosis-record-" + data.indexOf(item);
    return (
      <button
        key={id}
        type="button"
        aria-controls={id}
        className="cursor-pointer text-start text-[var(--color-brand)] hover:underline"
        onClick={() => {
          const record = document.getElementById(id) as HTMLDetailsElement;
          record.open = true;
          record.querySelector("summary")?.focus({ preventScroll: true });
          record.scrollIntoView({ block: "nearest" });
        }}
      >
        {title}
      </button>
    );
  }
  const affected = data.filter((item) => item.findings.length).length;
  const withoutFindings = data.filter(
    (item) => item.status === "no_findings"
  ).length;
  return (
    <>
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto pe-1">
        <Flex wrap gap="small" align="center">
          <strong>{label("conclusion")}</strong>
          {all.length ? (
            <Tag color="orange">
              {t("diagnosis.found", { count: all.length })}
            </Tag>
          ) : null}
          {Object.entries(report.counts)
            .filter(([, v]) => v > 0)
            .map(([k, v]) => (
              <Tag key={k}>
                {label(k)} {v}
              </Tag>
            ))}
          {withoutFindings > 0 && (
            <Tag>
              {label("no_findings")} {withoutFindings}
            </Tag>
          )}
          {targets.length === 1 && (
            <Button
              size="small"
              type="link"
              className="ms-auto"
              onClick={() => selectAll(targets[0])}
            >
              {label("all")}
            </Button>
          )}
        </Flex>
        {affected > 0 && (
          <p className="text-[var(--color-text-secondary)]">
            {t("diagnosis.overview", {
              affected,
              total: data.length,
              ready: editable.length,
            })}
          </p>
        )}
        {targets.length > 1 && <Alert type="info" title={label("separate")} />}
        {!access.center && all.length > 0 && (
          <Alert type="info" title={label("readOnly")} />
        )}
        {all.map(({ issue, items, ids, target: key, tasks }) => {
          const checked = chosen.some((g) => g.issue === issue);
          const mixed = !!target && key !== target;
          const title = summary(issue, items[0], zh);
          const translated = title !== readable(issue.phenomenon);
          const reason = report.evaluation ? "" : readable(issue.cause);
          const result = readable(items[0].answer);
          const proposal =
            issue.suggestion || (report.evaluation && issue.verification);
          const issueTargets = items.map((it) =>
            titles?.get(sourceName(it.source))
          );
          const name =
            items[0].agent_name ||
            (report.agents?.length === 1 ? report.agents[0] : "");
          const group = report.groups.find((group) =>
            group.finding_ids.includes(issue.id)
          );
          return (
            <Card
              key={issue.id}
              size="small"
              className="min-w-0 break-words"
              style={{
                borderColor: checked ? "var(--color-brand)" : undefined,
              }}
            >
              <Flex vertical gap={8}>
                <Flex justify="space-between" align="start" gap="small" wrap>
                  <Checkbox
                    className="min-w-0 flex-1"
                    disabled={!access.center || !!issue.blocked || mixed}
                    checked={checked}
                    onChange={() =>
                      onSelect(
                        checked
                          ? selected.filter((id) => !ids.includes(id))
                          : [...selected, ...ids]
                      )
                    }
                  >
                    <strong>{title}</strong>
                  </Checkbox>
                  {issue.blocked ? (
                    <Tag>{label(issue.blocked)}</Tag>
                  ) : !tasks.length ? (
                    <Tag>{label("pending")}</Tag>
                  ) : null}
                  {access.center &&
                    tasks.map((task) => (
                      <Link
                        className="text-[var(--color-brand)]"
                        key={task.task_id}
                        href={"/evolution/" + task.task_id}
                      >
                        {label("task." + task.status)}
                        {task.published_version
                          ? " v" + task.published_version
                          : ""}{" "}
                        · {label("viewTask")}
                      </Link>
                    ))}
                </Flex>
                <Flex gap="small" wrap align="center">
                  <Typography.Text type="secondary">
                    {[
                      name,
                      issue.agent_version_no && "v" + issue.agent_version_no,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </Typography.Text>
                  {targets.length > 1 && !issue.blocked && !mixed && (
                    <Button
                      type="link"
                      size="small"
                      onClick={() => selectAll(key)}
                    >
                      {label("allVersion")}
                    </Button>
                  )}
                  {items.length === 1 && result && (
                    <span>
                      {label("actual")} <strong>{result.slice(0, 150)}</strong>
                    </span>
                  )}
                  {(issue.expected ||
                    (items.length === 1 && items[0].reference)) && (
                    <span>
                      {label("expected")}{" "}
                      <strong>
                        {readable(issue.expected || items[0].reference).slice(
                          0,
                          200
                        )}
                      </strong>
                    </span>
                  )}
                </Flex>
                {items.length > 1 &&
                  items.map(
                    (item, index) =>
                      (item.answer || item.reference) && (
                        <div key={sourceName(item.source)}>
                          {sourceButton(item, issueTargets[index])}
                          {" · "}
                          {item.answer && (
                            <span>
                              {label("actual")}{" "}
                              {readable(item.answer).slice(0, 150)}
                            </span>
                          )}
                          {item.reference && (
                            <span>
                              {" · "}
                              {label("expected")}{" "}
                              {readable(item.reference).slice(0, 150)}
                            </span>
                          )}
                        </div>
                      )
                  )}
                {reason && (
                  <div>
                    <strong>{label("cause")}</strong>　{reason}
                  </div>
                )}
                {proposal && !translated && (
                  <div>
                    <strong>{label("suggestion")}</strong>　{readable(proposal)}
                  </div>
                )}
                {translated && (
                  <Typography.Text type="secondary">
                    {label("originalLanguage")}
                  </Typography.Text>
                )}
                {issue.blocked === "manual" && (
                  <Typography.Text type="secondary">
                    {label("manualReason")}
                  </Typography.Text>
                )}
                <Flex wrap gap={6}>
                  {issueTargets.map((title, j) =>
                    items.length > 1 && (items[j].answer || items[j].reference)
                      ? null
                      : sourceButton(items[j], title)
                  )}
                </Flex>
                <details>
                  <summary className="cursor-pointer text-[var(--color-text-secondary)]">
                    {label("explain")}
                  </summary>
                  {translated && <p>{readable(issue.phenomenon)}</p>}
                  {translated && issue.suggestion && (
                    <p>
                      {label("suggestion")} · {readable(issue.suggestion)}
                    </p>
                  )}
                  {(
                    ["impact", "alternative", "owner", "verification"] as const
                  ).map(
                    (k) =>
                      issue[k] &&
                      (k !== "verification" ||
                        translated ||
                        !report.evaluation) && (
                        <p key={k}>
                          {label(k)} · {readable(issue[k])}
                        </p>
                      )
                  )}
                  {issue.missing.length > 0 && (
                    <p>
                      {label("missing")} ·{" "}
                      {issue.missing
                        .map((m) =>
                          [
                            "effective_configuration",
                            "execution_steps",
                          ].includes(m)
                            ? label(m)
                            : readable(m)
                        )
                        .join(" · ")}
                    </p>
                  )}
                  {group && (
                    <div>
                      {label("affected")} {group.affected} · {label("failed")}{" "}
                      {group.failed ?? 0} · {label("insufficient_evidence")}{" "}
                      {group.insufficient_evidence ?? 0}
                    </div>
                  )}
                </details>
              </Flex>
            </Card>
          );
        })}
        <strong className="block">
          {label("sources")} ({data.length})
        </strong>
        {data.map((item, i) => (
          <div key={sourceName(item.source)}>
            <Source
              item={item}
              index={i}
              title={titles?.get(sourceName(item.source))}
              locate={onLocate}
            />
          </div>
        ))}
      </div>
      <Flex
        align="center"
        justify="space-between"
        wrap
        gap="small"
        className="shrink-0 border-t border-[var(--color-border)] pt-3"
      >
        <Space wrap>
          <strong>
            {label("selected")} {chosen.length}
          </strong>
          <span>
            {label("affected")} {records.size}
          </span>
        </Space>
        <Space>
          <Button
            type="text"
            disabled={!selected.length}
            onClick={() => onSelect([])}
          >
            {t("clear")}
          </Button>
          <Button
            type="primary"
            disabled={!access.center || !chosen.length || !report.history_id}
            onClick={() =>
              onLaunch(
                selectedSeed(
                  report,
                  selected,
                  t("diagnosis.optimize", {
                    title: shortTitle,
                  }),
                  state.objective
                ),
                selectedTitles
              )
            }
          >
            {t("traceStart")}
          </Button>
        </Space>
      </Flex>
    </>
  );
}

export function Diagnosis() {
  const [seed, launch] = useState<{ value: StartValues; titles: string[] }>();
  const state = useDiagnosis();
  const router = useRouter();
  const runsHref =
    useSearchParams()?.get("tab") === "runs"
      ? "/evaluation"
      : "/evaluation?tab=runs";
  const access = useEvolutionAccess();
  const t = useEvolutionText();
  const qc = useQueryClient();
  const [step, setStep] = useState<StepReference>();
  const [closed, setClosed] = useState(false);
  const [editing, setEditing] = useState(false);
  const saved = state.report;
  const evaluation = state.sources.some((s) => "agent_evaluation_id" in s);
  const names = new Map(
    state.origin?.chosen.map((entry) => [sourceName(entry.source), entry])
  );
  const titles = new Map(
    state.sources.map((source, i) => {
      const key = sourceName(source);
      const entry = names.get(key);
      const item = saved?.items[i];
      const kind =
        "trajectory_id" in source
          ? "executions"
          : "assistant_message_id" in source
            ? "replies"
            : "cases";
      return [
        key,
        [
          item?.title || entry?.title || readable(item?.question).slice(0, 40),
          t("diagnosis." + kind) + " " + (i + 1),
          entry?.startedAt && new Date(entry.startedAt).toLocaleString(),
        ]
          .filter(Boolean)
          .join(" · "),
      ];
    })
  );
  const initial = useRef(saved?.history_id);
  useEffect(() => {
    if (initial.current) {
      const id = initial.current;
      initial.current = undefined;
      void state.openHistory(id);
    }
  }, [state]);
  function open(id: number) {
    setStep(undefined);
    launch(undefined);
    setEditing(false);
    setClosed(false);
    void state.openHistory(id);
  }
  function close() {
    setClosed(true);
    setStep(undefined);
    launch(undefined);
    setEditing(false);
    state.select([]);
  }
  const heading =
    saved &&
    (readable(saved.title) ||
      (saved.items[0]?.findings[0] &&
        readable(saved.items[0].findings[0].phenomenon)) ||
      t("diagnosis.title"));
  const actions = !!state.sources.length && (
    <Flex align="center" gap="small">
      {access.observe && state.origin && (
        <Button size="small" onClick={() => router.push("/observability")}>
          {t("returnList")}
        </Button>
      )}
      {saved && (
        <Dropdown
          trigger={["click"]}
          menu={{
            items: [{ key: "again", label: t("diagnosis.again") }],
            onClick: () => setEditing(true),
          }}
        >
          <Button size="small">{t("diagnosis.more")}</Button>
        </Dropdown>
      )}
      <Button size="small" type="text" disabled={state.loading} onClick={close}>
        {t("diagnosis.close")}
      </Button>
    </Flex>
  );
  return (
    <div className="grid min-h-0 grid-cols-1 gap-5 md:h-[calc(100dvh-11rem)] md:grid-cols-[minmax(17rem,26%)_minmax(0,1fr)]">
      <DiagnosisHistory
        key={state.scope}
        active={state.opening ?? saved?.history_id}
        disabled={state.loading && !state.opening}
        auto={
          !closed && !state.sources.length && !state.loading && !state.error
        }
        open={open}
      />
      <section className="flex min-h-0 min-w-0 flex-col gap-3 max-md:max-h-[85dvh]">
        {state.error && (
          <Alert type="error" showIcon title={t("diagnosis.unavailable")} />
        )}
        {state.opening ? (
          <Spin />
        ) : saved && !editing ? (
          <>
            <Flex align="start" justify="space-between" wrap gap="small">
              <div className="min-w-0 flex-1">
                <Typography.Title level={4} className="!mb-1 break-words">
                  {heading}
                </Typography.Title>
                <Typography.Text type="secondary">
                  {[
                    ...(saved.agents ?? []),
                    ...new Set(
                      saved.items.flatMap((i) =>
                        [
                          ...i.findings.map((f) => f.agent_version_no),
                          ...(i.segments ?? []).map((s) => s.agent_version_no),
                          saved.evaluation?.agent_version_no,
                        ].map((v) => (v ? "v" + v : ""))
                      )
                    ),
                    saved.create_time &&
                      new Date(saved.create_time).toLocaleString(),
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </Typography.Text>
              </div>
              {actions}
            </Flex>
            <DiagnosisResults
              key={saved.history_id}
              report={saved}
              titles={titles}
              selected={state.selected}
              onSelect={(selected) => state.edit({ selected })}
              onLocate={setStep}
              onLaunch={(value, titles) => launch({ value, titles })}
            />
          </>
        ) : (
          <>
            {actions}
            <Card
              title={t("diagnosis.sources") + " (" + state.sources.length + ")"}
            >
              {!state.sources.length ? (
                <Flex gap="middle" wrap>
                  {access.observe && (
                    <Link href="/observability">
                      {t("diagnosis.chooseTraces")}
                    </Link>
                  )}
                  <Link href={runsHref}>{t("diagnosis.chooseReport")}</Link>
                </Flex>
              ) : (
                <Flex vertical gap="middle">
                  <Flex
                    className="max-h-48 overflow-y-auto"
                    vertical
                    gap="small"
                  >
                    {state.sources.map((source, i) => (
                      <Tag
                        className="!flex !items-center !justify-between !whitespace-normal !p-2"
                        key={sourceName(source)}
                        closable
                        onClose={() =>
                          state.select(
                            state.sources.filter((_, j) => j !== i),
                            state.origin
                          )
                        }
                      >
                        {titles.get(sourceName(source))}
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
                      loading={state.loading}
                      onClick={() => {
                        setStep(undefined);
                        setEditing(false);
                        void state.start().then(() =>
                          qc.invalidateQueries({
                            queryKey: ["diagnosisHistory", ...access.scope],
                          })
                        );
                      }}
                    >
                      {t(state.report ? "diagnosis.again" : "diagnosis.start")}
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
              )}
            </Card>

            {editing && saved && (
              <Button onClick={() => setEditing(false)}>{t("cancel")}</Button>
            )}
          </>
        )}
      </section>
      {seed && saved && (
        <StartTask
          seed={seed.value}
          findingTitles={seed.titles}
          onClose={() => launch(undefined)}
        />
      )}
      {saved && step?.trajectory_id && access.observe && (
        <Step reference={step} close={() => setStep(undefined)} />
      )}
      {saved && step?.agent_evaluation_id && access.evaluation && (
        <CaseEvidence reference={step} close={() => setStep(undefined)} />
      )}
    </div>
  );
}
