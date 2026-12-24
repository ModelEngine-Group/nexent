// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { lazy, Suspense, useState, useEffect, useRef } from "react";
import Link from "next/link";
import { ChevronDown } from "lucide-react";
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
import { expectation, problems, readable, selectedSeed } from "@/lib/diagnosis";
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
function RecordComparison({
  item,
  issue,
  title,
}: {
  item: Item;
  issue?: DiagnosisFinding;
  title?: string;
}) {
  const t = useEvolutionText();
  const label = (key: string) => t("diagnosis." + key);
  const question = readable(item.question);
  const answer = readable(item.answer);
  const expected = issue && expectation(item, issue);
  return (
    <Flex vertical gap={8} className="min-w-0 break-words">
      {!question && (item.title || title) && (
        <strong>{item.title || title}</strong>
      )}
      {question && (
        <div className="flex items-baseline gap-3">
          <strong className="shrink-0">{label("question")}</strong>
          <span className="whitespace-pre-wrap">{question}</span>
        </div>
      )}
      {expected && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="min-w-0 rounded-base bg-[var(--color-error-subtler)] px-3 py-2">
            <strong className="text-[var(--color-error)]">
              {label("actual")}
            </strong>
            <p className="mt-1 whitespace-pre-wrap">
              {answer || label("notRecorded")}
            </p>
          </div>
          <div
            className={
              "min-w-0 rounded-base px-3 py-2 " +
              (expected.answer
                ? "bg-[var(--color-success-subtler)]"
                : "bg-[var(--color-hover)]")
            }
          >
            <strong
              className={
                expected.answer ? "text-[var(--color-success-bold)]" : undefined
              }
            >
              {label(expected.label)}
            </strong>
            {expected.answer && (
              <p className="mt-1 whitespace-pre-wrap">{expected.answer}</p>
            )}
          </div>
        </div>
      )}
      {!issue && (
        <Tag className="self-start">
          {label(
            item.status === "insufficient_evidence"
              ? "needsConfirmation"
              : item.status
          )}
        </Tag>
      )}
    </Flex>
  );
}

function RecordEvidence({
  item,
  ids,
  locate,
}: {
  item: Item;
  ids: string[];
  locate: (ref: StepReference) => void;
}) {
  const t = useEvolutionText();
  const label = (key: string) => t("diagnosis." + key);
  const access = useEvolutionAccess();
  const evaluation = "agent_evaluation_id" in item.source;
  const { objective } = useDiagnosis();
  const findings = item.findings.filter((f) => ids.includes(f.id));
  const missing = [
    ...new Set([...item.missing, ...findings.flatMap((f) => f.missing ?? [])]),
  ];
  function field(key: string, value?: string) {
    return (
      value && (
        <div className="whitespace-pre-wrap break-words">
          <strong className="me-2">{label(key)}</strong>
          {value}
        </div>
      )
    );
  }
  return (
    <Flex vertical gap={6} className="min-w-0">
      {field(
        objective && item.feedback?.trim() === objective.trim()
          ? "feedbackAndGoal"
          : "feedback",
        item.feedback
      )}
      {findings.map((f) => (
        <div key={f.id} className="space-y-1">
          {!evaluation && field("observed", readable(f.phenomenon))}
          {!evaluation &&
            readable(f.expected) !== expectation(item, f).answer &&
            field("basis", readable(f.expected))}
          {field("alternative", readable(f.alternative))}
        </div>
      ))}
      {!!missing.length && (
        <div>
          <strong>{label("missingEvidence")}</strong>
          <ul className="list-disc ps-5">
            {missing.map((m) => (
              <li key={m}>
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
                  "effective_configuration",
                  "model_input_unverified",
                ].includes(m)
                  ? label(m)
                  : m}
              </li>
            ))}
          </ul>
        </div>
      )}
      {findings.flatMap((finding) =>
        [finding.evidence, finding.counterevidence].flatMap((refs, k) =>
          refs.map((ref, i) => (
            <Button
              key={[finding.id, k, i].join("-")}
              className="self-start !px-0"
              size="small"
              type="link"
              disabled={evaluation ? !access.evaluation : !access.observe}
              onClick={() => locate(ref)}
            >
              {label(k ? "counterevidence" : "originalRecord")} ·{" "}
              {ref.name || label(evaluation ? "caseLabel" : "executions")}
              {refs.length > 1 && " " + (i + 1)}
              {ref.recovered_by && " · " + label("recovered")}
            </Button>
          ))
        )
      )}
    </Flex>
  );
}

function TaskLinks({
  tasks,
}: {
  tasks: NonNullable<DiagnosisReport["tasks"]>[string];
}) {
  const t = useEvolutionText();
  const [latest, ...earlier] = tasks;
  function status(task: typeof latest) {
    return (
      t("diagnosis.task." + task.status) +
      (task.published_version ? " v" + task.published_version : "")
    );
  }
  return (
    <Flex align="center" gap={2}>
      <Link
        className="text-[var(--color-brand)]"
        href={"/evolution/" + latest.task_id}
      >
        {status(latest)} · {t("diagnosis.viewTask")}
      </Link>
      {earlier.length > 0 && (
        <Dropdown
          trigger={["click"]}
          menu={{
            items: earlier.map((task) => ({
              key: task.task_id,
              label: (
                <Link href={"/evolution/" + task.task_id}>
                  #{task.task_id} · {status(task)}
                </Link>
              ),
            })),
          }}
        >
          <Button
            type="text"
            size="small"
            aria-label={t("diagnosis.earlierTasks")}
            title={t("diagnosis.earlierTasks")}
            icon={<ChevronDown size={14} />}
          />
        </Dropdown>
      )}
    </Flex>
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
  const affected = data.filter((item) => item.findings.length).length;
  const withoutFindings = data.filter(
    (item) => item.status === "no_findings"
  ).length;
  return (
    <>
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pe-1 [&>*]:shrink-0">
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
        {all.map(({ issue, items, ids, target: key, tasks }, index) => {
          const checked = chosen.some((g) => g.issue === issue);
          const mixed = !!target && key !== target;
          const title = summary(issue, items[0], zh);
          const phenomenon = readable(issue.phenomenon);
          // Evaluation cause is a category code. Its business explanation is in the summary.
          const evaluation = "agent_evaluation_id" in items[0].source;
          const reason = evaluation
            ? phenomenon
            : readable(issue.cause) || phenomenon;
          const proposal =
            issue.suggestion || (evaluation && issue.verification);
          const name =
            items[0].agent_name ||
            (report.agents?.length === 1 ? report.agents[0] : "");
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
                <Flex justify="space-between" align="center" gap="small" wrap>
                  <Checkbox
                    className="min-w-0 flex-1"
                    aria-label={title}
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
                    <strong>
                      {label("issue")} {index + 1}
                    </strong>
                    {targets.length > 1 && (
                      <span className="ms-2 text-[var(--color-text-secondary)]">
                        {[
                          name,
                          issue.agent_version_no &&
                            "v" + issue.agent_version_no,
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                    )}
                  </Checkbox>
                  {targets.length > 1 && !issue.blocked && !mixed && (
                    <Button
                      type="link"
                      size="small"
                      onClick={() => selectAll(key)}
                    >
                      {label("allVersion")}
                    </Button>
                  )}
                  {issue.blocked ? (
                    <Tag>{label(issue.blocked)}</Tag>
                  ) : !tasks.length ? (
                    <Tag>{label("pending")}</Tag>
                  ) : null}
                  {access.center && tasks.length > 0 && (
                    <TaskLinks tasks={tasks} />
                  )}
                </Flex>
                {items.map((item) => (
                  <RecordComparison
                    key={sourceName(item.source)}
                    item={item}
                    issue={item.findings.find((f) => ids.includes(f.id))}
                    title={titles?.get(sourceName(item.source))}
                  />
                ))}
                <div className="border-t border-[var(--color-border)] pt-2">
                  <strong>{label("cause")}</strong>
                  <p className="mt-1 whitespace-pre-wrap">
                    {reason || label("notRecorded")}
                  </p>
                </div>
                {proposal && title === phenomenon && (
                  <div>
                    <strong>{label("suggestion")}</strong>
                    <Typography.Paragraph
                      className="mt-1 !mb-0 whitespace-pre-wrap"
                      ellipsis={{ rows: 2, expandable: "collapsible" }}
                    >
                      {readable(proposal)}
                    </Typography.Paragraph>
                  </div>
                )}
                {issue.blocked === "manual" && (
                  <Typography.Text type="secondary">
                    {label(
                      !issue.evidence?.length ||
                        (!evaluation && !issue.expected?.trim())
                        ? "needsConfirmation"
                        : "manualReason"
                    )}
                  </Typography.Text>
                )}
                <details className="border-t border-[var(--color-border)] pt-2">
                  <summary className="cursor-pointer text-[var(--color-brand)]">
                    {label("evidence")}
                  </summary>
                  {state.objective &&
                    !items.every(
                      (item) => item.feedback?.trim() === state.objective.trim()
                    ) && (
                      <p className="mt-2 whitespace-pre-wrap">
                        <strong className="me-2">
                          {label("analysisGoal")}
                        </strong>
                        {state.objective}
                      </p>
                    )}
                  {items.map((item, i) => (
                    <div className="mt-2" key={sourceName(item.source)}>
                      {items.length > 1 && (
                        <strong>
                          {titles?.get(sourceName(item.source)) || i + 1}
                        </strong>
                      )}
                      <RecordEvidence item={item} ids={ids} locate={onLocate} />
                    </div>
                  ))}
                </details>
              </Flex>
            </Card>
          );
        })}
        {data
          .filter((item) => !item.findings.length)
          .map((item) => (
            <Card key={sourceName(item.source)} size="small">
              <RecordComparison
                item={item}
                title={titles?.get(sourceName(item.source))}
              />
              {!!item.missing.length &&
                (item.status === "failed" ? (
                  <RecordEvidence item={item} ids={[]} locate={onLocate} />
                ) : (
                  <details className="mt-2">
                    <summary className="cursor-pointer text-[var(--color-brand)]">
                      {label("evidence")}
                    </summary>
                    <RecordEvidence item={item} ids={[]} locate={onLocate} />
                  </details>
                ))}
            </Card>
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
  const saved = state.report;
  const running =
    saved?.job_status === "queued" || saved?.job_status === "running";
  const jobId = running ? saved.history_id : undefined;
  const progress = useQuery({
    queryKey: ["diagnosisProgress", ...access.scope, jobId],
    enabled: !!jobId,
    queryFn: ({ signal }) => evolutionService.diagnosisDetail(jobId!, signal),
    refetchInterval: 3000,
    gcTime: 0,
    retry: false,
  });
  const { refreshReport } = state;
  useEffect(() => {
    if (jobId && progress.data)
      refreshReport({ ...progress.data.report, history_id: jobId });
  }, [jobId, progress.data, refreshReport]);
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
          item?.title ||
            entry?.title ||
            state.retryTitles.get(source) ||
            readable(item?.question).slice(0, 40),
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
    void state.openHistory(id);
  }
  const heading =
    saved &&
    (readable(saved.title) ||
      (saved.items[0]?.findings[0] &&
        readable(saved.items[0].findings[0].phenomenon)) ||
      t("diagnosis.title"));
  const returnToList = access.observe && state.origin && (
    <Button size="small" onClick={() => router.push("/observability")}>
      {t("returnList")}
    </Button>
  );
  const actions = !saved && !!state.sources.length && (
    <Flex align="center" gap="small">
      {returnToList}
      <Button size="small" disabled={state.loading} onClick={state.cancel}>
        {t("cancel")}
      </Button>
    </Flex>
  );
  return (
    <div className="grid min-h-0 grid-cols-1 gap-5 md:h-[calc(100dvh-11rem)] md:grid-cols-[minmax(17rem,26%)_minmax(0,1fr)]">
      <DiagnosisHistory
        key={state.scope}
        active={state.opening ?? saved?.history_id}
        auto={!saved && !state.sources.length && !state.loading && !state.error}
        open={open}
      />
      <section className="flex min-h-0 min-w-0 flex-col gap-3 max-md:max-h-[85dvh]">
        {state.error && (
          <Alert type="error" showIcon title={t("diagnosis.unavailable")} />
        )}
        {state.opening ? (
          <Spin />
        ) : saved && running ? (
          <Card>
            <Flex vertical gap="middle" role="status">
              <Flex align="center" gap="small">
                <Spin size="small" />
                <strong>{t("diagnosis." + saved.job_status)}</strong>
                {returnToList}
              </Flex>
              {saved.title && (
                <strong className="break-words">{saved.title}</strong>
              )}
              <span>
                {evaluation
                  ? t("diagnosis.batchProgress", {
                      count: state.sources.length,
                    })
                  : t("diagnosis.sourceProgress", {
                      done: saved.processed ?? 0,
                      total: state.sources.length,
                    })}
              </span>
              <Typography.Text type="secondary">
                {t("diagnosis.inBackground")}
              </Typography.Text>
              {progress.isError && (
                <Alert
                  type="warning"
                  title={t("diagnosis.unavailable")}
                  action={
                    <Button onClick={() => progress.refetch()}>
                      {t("load")}
                    </Button>
                  }
                />
              )}
            </Flex>
          </Card>
        ) : saved ? (
          <>
            <Flex align="start" justify="space-between" wrap gap="small">
              <div className="min-w-0 flex-1">
                <Typography.Title level={4} className="!mb-1 break-words">
                  {heading && heading.length >= 60 && saved.history_id
                    ? t("diagnosis.reportTitle") + " #" + saved.history_id
                    : heading}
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
              {returnToList}
              {saved.items.some((item) => item.status === "failed") && (
                <Button
                  size="small"
                  onClick={() => {
                    setStep(undefined);
                    state.retryFailed();
                  }}
                >
                  {t("diagnosis.again")}
                </Button>
              )}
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
                        closable={!state.loading}
                        onClose={() =>
                          state.sources.length === 1
                            ? state.cancel()
                            : state.edit({
                                sources: state.sources.filter(
                                  (_, j) => j !== i
                                ),
                              })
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
                        void state.start().then(() =>
                          qc.invalidateQueries({
                            queryKey: ["diagnosisHistory", ...access.scope],
                          })
                        );
                      }}
                    >
                      {t(state.error ? "diagnosis.again" : "diagnosis.start")}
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
