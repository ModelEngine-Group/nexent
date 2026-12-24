// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Checkbox,
  Flex,
  Input,
  Pagination,
  Spin,
  Tag,
} from "antd";
import {
  useEvolutionAccess,
  useEvolutionError,
  useEvolutionText,
} from "@/hooks/evolution/useEvolution";
import { expectation } from "@/lib/diagnosis";
import { sourceKey, taskInputKey } from "@/lib/evolution";
import { evaluationService } from "@/services/evaluationService";
import { evolutionService } from "@/services/evolutionService";
import type {
  DiagnosisSource,
  PrivateCase,
  StartValues,
  TraceSource,
} from "@/types/evolution";
import { EvaluationInputs, SetInput, useSetCases } from "./Inputs";
import { TracePicker, sourceName } from "./TracePicker";

type Row = PrivateCase & {
  key: string;
  original?: string;
  kind: string;
  missing?: string[];
};

async function loadQuestions(
  sources: DiagnosisSource[],
  history: StartValues["diagnosis"],
  signal: AbortSignal
) {
  const saved = history
    ? await evolutionService.diagnosisDetail(history.history_id, signal)
    : undefined;
  if (
    saved &&
    history &&
    saved.report.evaluation &&
    !sources.some((s) => "agent_evaluation_id" in s)
  ) {
    sources = [
      ...saved.report.items
        .filter((i) =>
          i.findings.some((f) => history.finding_ids.includes(f.id))
        )
        .map((i) => i.source),
      ...sources,
    ];
  }
  const traces = sources.filter(
    (s): s is TraceSource => "conversation_id" in s
  );
  const preview = traces.length
    ? await evaluationService.tracePreview(traces, undefined, "task", signal)
    : undefined;
  if (
    preview?.missing.length ||
    preview?.drafts.length !== (traces.length || undefined)
  )
    throw new Error("trace_unavailable");
  const rows: Row[] = (preview?.drafts ?? []).map((d) => {
    const key = sourceKey(d.source);
    const item = saved?.report.items.find(
      (i) => "conversation_id" in i.source && sourceKey(i.source) === key
    );
    const finding = item?.findings.find((f) =>
      history?.finding_ids.includes(f.id)
    );
    const ref = item && finding ? expectation(item, finding) : undefined;
    return {
      key,
      inputs: d.inputs,
      original: d.answer,
      source: d.source,
      is_target: true,
      review: "human_verified",
      session_id: d.session_id,
      turn_order: d.turn_order,
      missing: d.missing,
      kind: ref?.label ?? "noExpectation",
      label: { answer: ref?.answer ?? "" },
    };
  });
  for (const s of sources) {
    if (!("agent_evaluation_id" in s)) continue;
    const r = await evolutionService.diagnosisCase(
      s.agent_evaluation_id,
      s.agent_evaluation_case_id,
      signal
    );
    rows.push({
      key: sourceName(s),
      inputs: r.inputs,
      label: r.label ?? {},
      original: r.predict?.answer,
      is_target: true,
      review: "human_verified",
      kind: "referenceAnswer",
    });
  }
  return rows;
}

function sameInput(a: PrivateCase, b: PrivateCase) {
  return (
    !a.session_id &&
    !b.session_id &&
    a.inputs.query.trim() === b.inputs.query.trim() &&
    (a.inputs.context ?? "") === (b.inputs.context ?? "") &&
    JSON.stringify(a.inputs.attachment_refs ?? []) ===
      JSON.stringify(b.inputs.attachment_refs ?? [])
  );
}

function sameLabel(a: PrivateCase, b: PrivateCase) {
  return (
    !!a.label.answer?.trim() &&
    a.label.answer.trim() === b.label.answer?.trim() &&
    JSON.stringify(a.label.requirements ?? []) ===
      JSON.stringify(b.label.requirements ?? [])
  );
}

export function useValidationSettings(
  active: boolean,
  value: StartValues,
  change: (v: StartValues) => void,
  saved?: PrivateCase[]
) {
  const e = useEvolutionText();
  const fail = useEvolutionError();
  const { scope, observe } = useEvolutionAccess();
  const [extra, setExtra] = useState<TraceSource[]>([]);
  const [showHistory, openHistory] = useState(false);
  const [showSets, openSets] = useState(!!value.evaluation_set_id);
  const [page, setPage] = useState(1);
  const [omitted, omit] = useState<number[]>([]);
  const [edits, edit] = useState<Record<string, PrivateCase["label"]>>({});
  const [confirmed, confirm] = useState("");
  const [accepted, accept] = useState("");
  const targets = value.trace_sources ?? [];
  const sources = [...targets, ...extra];
  const questions = useQuery({
    queryKey: ["validationSources", ...scope, sources, value.diagnosis],
    queryFn: ({ signal }) => loadQuestions(sources, value.diagnosis, signal),
    enabled: active && (!!sources.length || !!value.diagnosis),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const cases = useSetCases(active ? value.evaluation_set_id : undefined);
  if (!active) return { ready: true, view: null, material: {} };
  const rows = (questions.data ?? []).map((row) => {
    const control = extra.some((s) => sourceKey(s) === row.key);
    const prior = saved?.find(
      (r) => r.source && sourceKey(r.source) === row.key
    );
    return {
      ...row,
      is_target: !control,
      kind: control ? "original" : row.kind,
      label:
        edits[row.key] ??
        prior?.label ??
        (control ? { answer: row.original ?? "" } : row.label),
    };
  });
  const focus = rows.filter((r) => r.is_target);
  const controls = rows.filter((r) => !r.is_target);
  const setRows: PrivateCase[] = (cases.data ?? []).map((c) => ({
    inputs: c.inputs,
    label: c.label ?? {},
    review: "human_verified",
    is_target: false,
    session_id: c.session_id ?? undefined,
    turn_order: c.turn_order || undefined,
    set_ref: {
      evaluation_set_id: value.evaluation_set_id!,
      evaluation_set_case_id: c.evaluation_set_case_id,
    },
  }));
  const matches = focus.map((row) => setRows.filter((c) => sameInput(c, row)));
  const conflict = matches.some((group, i) =>
    group.some((c) => !sameLabel(c, focus[i]))
  );
  const covered =
    matches.length > 0 &&
    matches.every((g, i) => g.length === 1 && sameLabel(g[0], focus[i]));
  const excluded = new Set(rows.map((r) => taskInputKey(r.inputs)));
  const available = setRows.filter(
    (c) => !excluded.has(taskInputKey(c.inputs))
  );
  const selected = available.filter(
    (c) => !omitted.includes(c.set_ref!.evaluation_set_case_id)
  );
  const independent =
    selected.length > 0 ||
    controls.some(
      (c) =>
        !focus.some((t) => taskInputKey(c.inputs) === taskInputKey(t.inputs))
    );
  const duplicate =
    new Set(rows.map((r) => taskInputKey(r.inputs))).size !== rows.length;
  const needsReview = rows.some(
    (r) => !r.is_target || r.kind === "aiExpectation" || r.missing?.length
  );
  const invalid = rows.some(
    (r) =>
      !r.inputs.query.trim() ||
      (!r.label.answer?.trim() && !r.label.requirements?.length)
  );
  const signature = JSON.stringify([
    value.evaluation_set_id,
    rows,
    setRows,
    omitted,
  ]);
  const mismatch = !!value.evaluation_set_id && !!cases.data && !covered;
  const ready =
    !!value.primary_evaluator_id &&
    !!focus.length &&
    !questions.isFetching &&
    !questions.error &&
    (!value.evaluation_set_id ||
      (!!cases.data && !cases.isFetching && !cases.error)) &&
    !invalid &&
    independent &&
    !duplicate &&
    (!needsReview || confirmed === signature) &&
    (!mismatch || accepted === signature);
  const useSet =
    covered &&
    !extra.length &&
    !omitted.length &&
    setRows.length === selected.length + focus.length;
  const reviewed = rows.map((r) => ({
    inputs: r.inputs,
    label: r.label,
    source: r.source,
    review: r.review,
    is_target: r.is_target,
    session_id: r.session_id,
    turn_order: r.turn_order,
  }));
  const material: Partial<StartValues> = useSet
    ? {
        evaluation_set_id: value.evaluation_set_id,
        matched_cases: reviewed,
        target_case_ids: matches.map(
          (g) => g[0].set_ref!.evaluation_set_case_id
        ),
      }
    : {
        cases: ready ? [...reviewed, ...selected] : undefined,
      };
  function choose(id?: number) {
    change({ evaluation_set_id: id });
    omit([]);
    setPage(1);
    accept("");
  }
  function update(row: Row, label: PrivateCase["label"]) {
    edit({ ...edits, [row.key]: { ...row.label, ...label } });
    confirm("");
    accept("");
  }
  function question(row: Row) {
    return (
      <Flex vertical gap={6} className="rounded-base border p-3" key={row.key}>
        <Flex align="center" justify="space-between" gap={8}>
          <strong className="whitespace-pre-wrap break-words">
            {row.inputs.query || e("missingData")}
          </strong>
          {!row.is_target && (
            <Button
              type="text"
              size="small"
              onClick={() =>
                setExtra(extra.filter((s) => sourceKey(s) !== row.key))
              }
            >
              {e("removeRow")}
            </Button>
          )}
        </Flex>
        {row.original && (
          <div className="line-clamp-3 break-words text-[var(--color-text-secondary)]">
            {e("actualAnswer")} · {row.original}
          </div>
        )}
        <label>
          {row.is_target && row.kind !== "noExpectation"
            ? e("diagnosis." + row.kind)
            : e("expected")}
          <Input.TextArea
            aria-label={e("expected")}
            autoSize={{ minRows: 1, maxRows: 4 }}
            value={row.label.answer}
            onChange={(ev) => update(row, { answer: ev.target.value })}
          />
        </label>
        {!!row.missing?.length && (
          <Alert type="warning" title={e("checkContext")} />
        )}
        <details>
          <summary className="cursor-pointer text-body-1">
            {e("advanced")}
          </summary>
          {row.inputs.context && (
            <div className="whitespace-pre-wrap">{row.inputs.context}</div>
          )}
          {row.inputs.attachment_refs?.map((ref) => (
            <div className="break-all" key={ref}>
              {ref}
            </div>
          ))}
          <Input.TextArea
            placeholder={e("processChecks")}
            value={row.label.requirements?.join("\n")}
            onChange={(ev) =>
              update(row, { requirements: ev.target.value.split("\n") })
            }
          />
        </details>
      </Flex>
    );
  }
  const view = (
    <Flex vertical gap={10} className="rounded-lg border p-3">
      <strong>{e("validationSettings")}</strong>
      <EvaluationInputs hideSet value={value} change={change} />
      <strong>
        {e("repairCases")} · {focus.length}
      </strong>
      {questions.isFetching && <Spin />}
      {questions.error && (
        <Alert
          type="error"
          title={fail(questions.error)}
          action={
            <Button
              onClick={() => {
                setExtra([]);
                void questions.refetch();
              }}
            >
              {e("load")}
            </Button>
          }
        />
      )}
      {focus.map(question)}
      <strong>
        {e("regressionCases")} · {controls.length + selected.length}
      </strong>
      {controls.map(question)}
      <Flex gap={8} wrap>
        {observe && (
          <Button onClick={() => openHistory(!showHistory)}>
            {e("pickHistory")}
          </Button>
        )}
        <Button
          onClick={() => {
            openSets(!showSets);
            if (showSets) choose();
          }}
        >
          {e(showSets ? "removeSet" : "pickSet")}
        </Button>
      </Flex>
      {showHistory && (
        <TracePicker
          forValidation
          agentId={value.agent_id}
          loading={questions.isFetching}
          sources={sources}
          select={(items) =>
            setExtra(
              items.filter(
                (item) =>
                  !targets.some(
                    (s) =>
                      "conversation_id" in s && sourceKey(s) === sourceKey(item)
                  )
              )
            )
          }
        />
      )}
      {showSets && (
        <SetInput value={value} change={(v) => choose(v.evaluation_set_id)} />
      )}
      {cases.isFetching && <Spin />}
      {cases.error && <Alert type="error" title={fail(cases.error)} />}
      {covered && (
        <Tag color="success">
          {e("sourceMatched")} ·{" "}
          {matches
            .map((g) => "#" + g[0].set_ref!.evaluation_set_case_id)
            .join(", ")}
        </Tag>
      )}
      {mismatch && (
        <Alert
          showIcon
          type="warning"
          title={e(conflict ? "answerConflict" : "noCoverage")}
          description={
            <Flex gap={6} wrap>
              <Button
                size="small"
                disabled={accepted === signature}
                onClick={() => accept(signature)}
              >
                {e(accepted === signature ? "sourceIncluded" : "includeSource")}
              </Button>
              <Button size="small" onClick={() => choose()}>
                {e("chooseAnother")}
              </Button>
            </Flex>
          }
        />
      )}
      {!!available.length && (
        <details>
          <summary className="cursor-pointer">
            {e("viewControls")} ({selected.length}/{available.length})
          </summary>
          <Flex vertical gap={6} className="pt-2">
            {available.slice((page - 1) * 6, page * 6).map((c) => {
              const id = c.set_ref!.evaluation_set_case_id;
              return (
                <Checkbox
                  key={id}
                  checked={!omitted.includes(id)}
                  disabled={!!c.session_id}
                  onChange={(ev) =>
                    omit(
                      ev.target.checked
                        ? omitted.filter((k) => k !== id)
                        : [...omitted, id]
                    )
                  }
                >
                  #{id} · {c.inputs.query}{" "}
                  <span className="text-[var(--color-text-secondary)]">
                    {e("expected")} ·{" "}
                    {c.label.answer || c.label.requirements?.join(", ")}
                  </span>
                </Checkbox>
              );
            })}
            <Pagination
              current={page}
              onChange={setPage}
              size="small"
              hideOnSinglePage
              pageSize={6}
              total={available.length}
            />
          </Flex>
        </details>
      )}
      {duplicate && <Alert type="warning" title={e("duplicateMaterial")} />}
      {!independent && <TypographyHint text={e("needRegression")} />}
      {needsReview && (
        <Checkbox
          checked={confirmed === signature}
          onChange={(ev) => confirm(ev.target.checked ? signature : "")}
        >
          {e("confirmAnswers")}
        </Checkbox>
      )}
    </Flex>
  );
  return { ready, view, material };
}

function TypographyHint({ text }: { text: string }) {
  return (
    <span className="text-body-1 text-[var(--color-text-secondary)]">
      {text}
    </span>
  );
}
