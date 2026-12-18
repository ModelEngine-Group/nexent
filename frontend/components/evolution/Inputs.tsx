// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState, type ReactNode } from "react";
import { Select, Flex, Alert, Radio } from "antd";
import {
  useEvolutionQuery,
  useEvolutionText,
} from "@/hooks/evolution/useEvolution";
import { evolutionService as service } from "@/services/evolutionService";
import type { StartValues } from "@/types/evolution";
interface Props {
  value: StartValues;
  change: (patch: StartValues) => void;
  readOnly?: boolean;
}
export function AgentInputs({ value, change, readOnly }: Props) {
  const e = useEvolutionText();
  const agents = useEvolutionQuery(["agents"], service.agents);
  const versions = useEvolutionQuery(
    ["versions", value.agent_id],
    () => service.versions(value.agent_id!),
    !!value.agent_id
  );
  return (
    <>
      <Flex gap={16}>
        <label className="flex min-w-0 flex-1 flex-col gap-1.5">
          {e("agent")}
          <Select
            aria-label={e("agent")}
            showSearch={{ optionFilterProp: "label" }}
            disabled={readOnly}
            value={value.agent_id}
            loading={agents.isFetching}
            options={agents.data?.map((a) => ({
              value: a.agent_id,
              label: a.display_name || a.name || "#" + a.agent_id,
            }))}
            onChange={(agent_id) =>
              change({
                agent_id,
                agent_version_no: undefined,
                components: [],
                allow_tool_config: false,
              })
            }
          />
        </label>
        <label className="flex min-w-0 flex-1 flex-col gap-1.5">
          {e("version")}
          <Select
            aria-label={e("version")}
            disabled={readOnly || !value.agent_id}
            placeholder={!value.agent_id ? e("pickAgent") : undefined}
            value={value.agent_version_no}
            loading={versions.isFetching}
            options={versions.data
              ?.filter((v) => v.version_no > 0 && v.status !== "DISABLED")
              .map((v) => ({
                value: v.version_no,
                label:
                  "v" +
                  v.version_no +
                  (v.version_name ? " · " + v.version_name : ""),
              }))}
            onChange={(agent_version_no) =>
              change({
                agent_version_no,
                components: [],
                allow_tool_config: false,
              })
            }
          />
        </label>
      </Flex>
      {(agents.isError || versions.isError) && (
        <Alert type="error" title={e("failed")} />
      )}
    </>
  );
}
export function SetInput({ value, change, readOnly }: Props) {
  const e = useEvolutionText();
  const sets = useEvolutionQuery(["sets"], service.sets);
  return (
    <label className="flex min-w-0 flex-1 flex-col gap-1.5">
      {e("set")}
      <Select
        aria-label={e("set")}
        showSearch={{ optionFilterProp: "label" }}
        status={sets.isError ? "error" : undefined}
        notFoundContent={sets.isError ? e("failed") : undefined}
        loading={sets.isFetching}
        disabled={readOnly}
        options={sets.data?.map((s) => ({
          value: s.evaluation_set_id,
          label: s.name + " (" + (s.case_count ?? "—") + ")",
        }))}
        value={value.evaluation_set_id}
        onChange={(evaluation_set_id) =>
          change({
            evaluation_set_id,
            target_case_ids: undefined,
            case_ids: undefined,
            focus_case_ids: undefined,
          })
        }
      />
    </label>
  );
}
export function EvaluationInputs({
  hideSet = false,
  focusSelector,
  ...props
}: Props & { hideSet?: boolean; focusSelector?: ReactNode }) {
  const e = useEvolutionText();
  const { value, change } = props;
  const [order, setOrder] = useState<number[]>([]);
  const primary = value.primary_evaluator_id;
  const ids = [
    ...new Set([
      ...(primary ? [primary] : []),
      ...(value.required_evaluator_ids ?? []),
    ]),
  ];
  const selected = [
    ...order.filter((id) => ids.includes(id)),
    ...ids.filter((id) => !order.includes(id)),
  ];
  const choose = (next: number[], focus = primary) => {
    const id = focus && next.includes(focus) ? focus : next[0];
    setOrder(next);
    change({
      primary_evaluator_id: id,
      required_evaluator_ids: next.filter((item) => item !== id),
    });
  };
  const evaluators = useEvolutionQuery(["evaluators"], service.evaluators);
  const options = evaluators.data
    ?.filter((ev) => ev.status === "PUBLISHED")
    .map((ev) => ({
      value: ev.evaluator_id,
      label: ev.name,
      threshold: ev.pass_threshold,
    }));
  return (
    <>
      <Flex vertical gap={6}>
        <Flex gap={16}>
          {!hideSet && <SetInput {...props} />}
          {focusSelector}
        </Flex>
        {!value.trace_sources && focusSelector && (
          <span className="text-body-1 text-[var(--color-text-secondary)]">
            {e("focusHint")}
          </span>
        )}
      </Flex>
      <Flex vertical gap={6}>
        <span>{e("evaluators")}</span>
        <Select<number[]>
          aria-label={e("evaluators")}
          mode="multiple"
          allowClear
          maxCount={5}
          placeholder={e("selectEvaluators")}
          showSearch={{ optionFilterProp: "label" }}
          value={selected}
          options={options}
          loading={evaluators.isFetching}
          onChange={(next) => choose(next)}
        />
        {selected.length > 1 && (
          <>
            <span className="text-body-1 text-[var(--color-text-secondary)]">
              {e("roleHint")}
            </span>
            <Radio.Group
              aria-label={e("optimizeFor")}
              value={primary}
              onChange={(event) => choose(selected, event.target.value)}
            >
              <Flex vertical gap={6}>
                {selected.map((id) => {
                  const item = options?.find((o) => o.value === id);
                  return (
                    <Flex
                      key={id}
                      align="center"
                      justify="space-between"
                      gap={8}
                    >
                      <Radio value={id}>{item?.label ?? "#" + id}</Radio>
                      <span className="shrink-0 text-body-1">
                        {e(id === primary ? "optimizeFor" : "mustPass")}
                        {item?.threshold != null &&
                          " · " + e("passAt", { score: item.threshold })}
                      </span>
                    </Flex>
                  );
                })}
              </Flex>
            </Radio.Group>
          </>
        )}
      </Flex>
      {evaluators.isError && <Alert type="error" title={e("failed")} />}
    </>
  );
}
export function useSetCases(setId?: number) {
  return useEvolutionQuery(
    ["cases", setId],
    () => service.cases(setId!),
    !!setId
  );
}
export function CaseInput({
  cases,
  value,
  label,
  onChange,
  maxCount,
}: {
  cases: ReturnType<typeof useSetCases>;
  value?: number[];
  label: string;
  maxCount?: number;
  onChange: (ids: number[]) => void;
}) {
  return (
    <label className="flex min-w-0 flex-col gap-1.5">
      {label}
      <Select
        aria-label={label}
        mode="multiple"
        showSearch={{ optionFilterProp: "label" }}
        maxTagCount={3}
        status={cases.isError ? "error" : undefined}
        value={value}
        loading={cases.isFetching}
        disabled={!cases.data?.length || maxCount === 0}
        maxCount={maxCount}
        options={cases.data?.map((c) => ({
          value: c.evaluation_set_case_id,
          label: "#" + c.evaluation_set_case_id + " · " + c.inputs.query,
        }))}
        onChange={onChange}
      />
    </label>
  );
}
