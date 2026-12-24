// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  DiagnosisReport,
  DiagnosisFinding,
  StartValues,
  StepReference,
} from "@/types/evolution";
import { reportSeed } from "./evolution";

export function readable(value: unknown): string {
  if (value == null) return "";
  if (typeof value === "object") {
    if (Array.isArray(value)) return value.map(readable).join(" · ");
    const fields = value as Record<string, unknown>;
    for (const key of [
      "answer",
      "text",
      "content",
      "reason",
      "summary",
      "query",
    ])
      if (fields[key] != null) return readable(fields[key]);
    return Object.entries(fields)
      .map(([k, v]) => k + " · " + readable(v))
      .join("\n");
  }
  const text = String(value).trim();
  if (/^[{["]/.test(text)) {
    try {
      return readable(JSON.parse(text));
    } catch {
      return text;
    }
  }
  return text;
}

type Item = DiagnosisReport["items"][number];
export function expectation(item: Item, finding: DiagnosisFinding) {
  if ("agent_evaluation_id" in item.source) {
    const answer = readable(item.reference);
    return { label: answer ? "referenceAnswer" : "noExpectation", answer };
  }
  if (item.user_expectation?.trim())
    return { label: "userExpectation", answer: item.user_expectation };
  const full = readable(finding.expected);
  if (!full || item.status === "insufficient_evidence")
    return { label: "noExpectation", answer: "" };
  // Older reports can include several worked examples. Only shorten an explicit, unique output.
  const outputs = [
    ...full.matchAll(
      /(?:^|[，。；;、,]\s*)(?:仅|只|最终)输出(?:整数|数字)?\s*(?:为|是|[：:])?\s*(-?\d+(?:\.\d+)?)(?=\s*(?:[。；;，,]|$))/g
    ),
  ];
  const answer =
    finding.expected_answer?.trim() ||
    (outputs.length === 1 ? outputs[0][1] : full);
  return { label: "aiExpectation", answer };
}

interface Problem {
  issue: DiagnosisFinding;
  target: string;
  ids: string[];
  items: Item[];
  tasks: NonNullable<DiagnosisReport["tasks"]>[string];
}

export function problems(report: DiagnosisReport) {
  const groups = new Map<string, Problem>();
  for (const item of report.items) {
    for (const issue of item.findings) {
      const target = issue.agent_id + "/" + issue.agent_version_no;
      const key = JSON.stringify([
        target,
        issue.phenomenon,
        issue.cause,
        issue.expected,
        issue.suggestion,
        issue.verification,
        issue.blocked,
      ]);
      const group: Problem = groups.get(key) ?? {
        issue,
        target,
        ids: [],
        items: [],
        tasks: [],
      };
      group.ids.push(issue.id);
      if (!group.items.includes(item)) group.items.push(item);
      for (const task of report.tasks?.[issue.id] ?? [])
        if (!group.tasks.some((x) => x.task_id === task.task_id))
          group.tasks.push(task);
      groups.set(key, group);
    }
  }
  for (const group of groups.values())
    group.tasks.sort((a, b) => b.task_id - a.task_id);
  return [...groups.values()];
}

export function selectedSeed(
  report: DiagnosisReport,
  selected: string[],
  title: string,
  objective: string
): StartValues {
  const items = report.items.filter((item) =>
    item.findings.some((f) => selected.includes(f.id))
  );
  const issues = items.flatMap((item) =>
    item.findings.filter((f) => selected.includes(f.id))
  );
  const common = {
    agent_id: issues[0].agent_id,
    agent_version_no: issues[0].agent_version_no,
    diagnosis: {
      history_id: report.history_id!,
      finding_ids: issues.map((f) => f.id),
    },
    title: title.slice(0, 100),
    objective: [
      ...new Set(
        [
          objective.trim(),
          ...issues.map((f) => f.suggestion || f.expected || f.verification),
        ].filter(Boolean)
      ),
    ].join("\n"),
  };
  const trace_sources = items.map((item) => item.source);
  if (report.evaluation) {
    const seed = reportSeed(
      report.evaluation,
      items.map((item) => ({
        agent_evaluation_case_id:
          "agent_evaluation_case_id" in item.source
            ? item.source.agent_evaluation_case_id
            : 0,
        evaluation_set_case_id: item.evaluation_set_case_id ?? 0,
      }))
    );
    if (seed?.primary_evaluator_id) return { ...common, ...seed };
    return { ...common, trace_sources };
  }
  const refs = (values: StepReference[]) =>
    values.map(({ trajectory_id, node_id, trace_id, span_id }) => ({
      trajectory_id,
      node_id,
      trace_id,
      span_id,
    }));
  return {
    ...common,
    trace_sources,
    issues: issues.map(
      ({ cause, expected, verification, evidence, counterevidence }) => ({
        cause,
        expected,
        verification,
        evidence: refs(evidence),
        counterevidence: refs(counterevidence),
      })
    ),
  };
}
