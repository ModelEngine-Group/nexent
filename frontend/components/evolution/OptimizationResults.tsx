// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Alert, Collapse, Flex, Spin, Tag } from "antd";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import {
  useEvolutionAccess,
  useEvolutionText,
} from "@/hooks/evolution/useEvolution";
import { readable } from "@/lib/diagnosis";
import { evolutionService } from "@/services/evolutionService";
import type { Validation, StageSummary } from "@/types/evolution";

const tableClass =
  "w-full text-start [&_th]:text-start [&_th]:!p-2 [&_td]:!p-2 [&_th]:bg-[var(--color-hover)] [&_tr]:border-b [&_tr]:border-[var(--color-border)]";

function useAnswers(id?: number) {
  const { scope, evaluation } = useEvolutionAccess();
  return useQuery({
    queryKey: ["evolutionAnswers", ...scope, id],
    enabled: evaluation && !!id,
    queryFn: ({ signal }) => evolutionService.reportAnswers(id!, signal),
    retry: false,
    gcTime: 0,
  });
}

function CaseComparison({
  validation: v,
  stage,
}: {
  validation: Validation;
  stage: StageSummary;
}) {
  const e = useEvolutionText();
  const before = useAnswers(v.baseline?.report_evaluation_id);
  const after = useAnswers(stage.report_evaluation_id);
  if (before.isLoading || after.isLoading) return <Spin />;
  const answers = before.data || after.data;
  return (
    <>
      {(before.isError || after.isError) && (
        <Alert type="warning" title={e("unavailableAnswers")} />
      )}
      <div className="overflow-x-auto">
        <table
          className={
            tableClass +
            " table-fixed min-w-[34rem] whitespace-pre-wrap break-words"
          }
        >
          <thead>
            <tr>
              <th>{e("diagnosis.question")}</th>
              {answers && (
                <>
                  <th>{e("diagnosis.expected")}</th>
                  <th>{e("originalVersion")}</th>
                  <th>{e("optimizedVersion")}</th>
                </>
              )}
              <th>{e("caseScores")}</th>
              <th>{e("changeLabel")}</th>
            </tr>
          </thead>
          <tbody>
            {v.case_changes?.map((row) => {
              const id = row.case_id;
              const old = before.data?.get(id),
                next = after.data?.get(id);
              const result =
                row.before == null || row.after == null
                  ? "notComparable"
                  : row.before === row.after
                    ? "unchanged"
                    : row.after > row.before
                      ? "improvements"
                      : "regressions";
              return (
                <tr key={id}>
                  <td>
                    {readable(next?.question ?? old?.question) || "#" + id}
                  </td>
                  {answers && (
                    <>
                      <td>
                        {readable(next?.expected ?? old?.expected) || "—"}
                      </td>
                      <td>{readable(old?.answer) || "—"}</td>
                      <td>{readable(next?.answer) || "—"}</td>
                    </>
                  )}
                  <td>
                    {row.before ?? "—"} → {row.after ?? "—"}
                  </td>
                  <td>
                    <Tag
                      color={
                        result === "improvements"
                          ? "success"
                          : result === "regressions"
                            ? "error"
                            : "default"
                      }
                    >
                      {e(result)}
                    </Tag>
                    {row.passed != null &&
                      e(row.passed ? "passed" : "notPassed")}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}

export function OptimizationResults({
  validation: v,
}: {
  validation: Validation;
}) {
  const e = useEvolutionText();
  const { evaluation } = useEvolutionAccess();
  if (v.target && !v.full && !v.joint)
    return <Alert type="info" showIcon title={e("partialValidation")} />;
  const stage = v.from_baseline ?? v.full ?? v.joint ?? v;
  const { total, improvements, regressions } = stage;
  const after = stage.after_passed ?? stage.passed;
  // Joint runs may have baseline results only for the control cases.
  const baseline = v.baseline?.total === total ? v.baseline : undefined;
  const before =
    v.joint || (v.baseline && !baseline)
      ? undefined
      : (stage.before_passed ?? baseline?.after_passed ?? baseline?.passed);
  const comparable = before != null && after != null && !!total;
  const originalScore = baseline?.score;
  const newScore = stage.score;
  const original =
    v.full && !v.from_baseline ? "comparisonVersion" : "originalVersion";
  const diff = (value: number) => (value > 0 ? "+" : "") + value;
  const rate = (count: number) =>
    total ? Number(((100 * count) / total).toFixed(1)) : 0;
  const link = (id: number | undefined, label: string) =>
    evaluation &&
    !!id && (
      <Link href={"/evaluation/" + id}>
        {e(label)} ·{" "}
        <span>
          {e("report")} #{id}
        </span>
      </Link>
    );
  return (
    <Flex vertical gap={10}>
      {!comparable && <span>{e("incompleteComparison")}</span>}
      {!!total && after != null && (
        <div className="overflow-x-auto">
          <table
            aria-label={e("effect")}
            className={tableClass + " min-w-[26rem] tabular-nums"}
          >
            <thead>
              <tr>
                <th>{e("metricLabel")}</th>
                <th>{e(original)}</th>
                <th>{e("optimizedVersion")}</th>
                <th>{e("changeLabel")}</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>{e("passRate")}</td>
                <td>{comparable ? rate(before) + "%" : "—"}</td>
                <td>
                  <strong>{rate(after)}%</strong>
                </td>
                <td>
                  {comparable
                    ? diff(rate(after - before)) + " " + e("pointsUnit")
                    : "—"}
                </td>
              </tr>
              <tr>
                <td>{e("passedCases")}</td>
                <td>{comparable ? before + "/" + total : "—"}</td>
                <td>
                  {after}/{total}
                </td>
                <td>{comparable ? diff(after - before) : "—"}</td>
              </tr>
              <tr>
                <td>{e("failedCases")}</td>
                <td>{comparable ? total - before : "—"}</td>
                <td>{total - after}</td>
                <td>{comparable ? diff(before - after) : "—"}</td>
              </tr>
              {originalScore != null && newScore != null && comparable && (
                <tr>
                  <td>{e("meanScore")}</td>
                  <td>{Number(originalScore.toFixed(4))}</td>
                  <td>{Number(newScore.toFixed(4))}</td>
                  <td>{diff(Number((newScore - originalScore).toFixed(4)))}</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}
      <Flex wrap gap={8}>
        {improvements && (
          <Tag color="success">
            {e("improvements")} {improvements.length}
          </Tag>
        )}
        {regressions && (
          <Tag color={regressions.length ? "error" : "default"}>
            {e("regressions")} {regressions.length}
          </Tag>
        )}
        {comparable && improvements && regressions && (
          <Tag>
            {e("unchanged")} {total - improvements.length - regressions.length}
          </Tag>
        )}
      </Flex>
      {evaluation && (
        <Flex wrap gap={16}>
          {link(v.baseline?.report_evaluation_id, "originalVersion")}
          {link(stage.report_evaluation_id, "optimizedVersion")}
        </Flex>
      )}
      {!!v.case_changes?.length && (
        <Collapse
          size="small"
          destroyOnHidden
          items={[
            {
              key: "compare",
              label: e("compareCases"),
              children: <CaseComparison validation={v} stage={stage} />,
            },
          ]}
        />
      )}
    </Flex>
  );
}
