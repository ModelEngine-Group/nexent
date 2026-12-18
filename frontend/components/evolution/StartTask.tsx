// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState, useEffect } from "react";
import {
  Button,
  Drawer,
  Alert,
  Input,
  InputNumber,
  Checkbox,
  Segmented,
  Collapse,
  Typography,
  Flex,
  Spin,
  Tag,
  Space,
} from "antd";
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import {
  useEvolutionAccess,
  useEvolutionMutation,
  useEvolutionText,
  useEvolutionError,
} from "@/hooks/evolution/useEvolution";
import { formRequest, groupComponents } from "@/lib/evolution";
import { evolutionService as service } from "@/services/evolutionService";
import type { ComponentId, Preview, StartValues } from "@/types/evolution";
import {
  AgentInputs,
  EvaluationInputs,
  useSetCases,
  CaseInput,
} from "./Inputs";
import { CoverageInput, FocusInput } from "./CaseSelection";

export function ScopePicker({
  value,
  change,
  preview,
}: {
  value: StartValues;
  change: (v: StartValues) => void;
  preview?: Preview;
}) {
  const e = useEvolutionText();
  const selected = value.components ?? [];
  const option = (id: ComponentId) =>
    preview?.component_options.find((o) => o.component === id);
  const toggle = (id: ComponentId, checked: boolean) =>
    change({
      components: checked
        ? [...selected, id]
        : selected.filter((item) => item !== id),
    });
  const custom = value.scope_mode === "custom";
  const scripts = option("skill_script");
  const allowScripts = custom
    ? selected.includes("skill_script")
    : !!value.allow_skill_script;
  const preset = option("tool_config");
  const allowPreset = custom
    ? selected.includes("tool_config")
    : !!value.allow_tool_config;
  return (
    <Flex vertical gap={12}>
      <Flex justify="space-between" align="center">
        <strong>{e("scope")}</strong>
        <Segmented
          value={value.scope_mode ?? "auto"}
          options={["auto", "custom"].map((mode) => ({
            label: e(mode),
            value: mode,
          }))}
          onChange={(mode) =>
            change({
              scope_mode: mode === "auto" ? "auto" : "custom",
              components: [],
              allow_tool_config: false,
              allow_skill_script: false,
            })
          }
        />
      </Flex>
      <Typography.Text type="secondary">{e("scopeHint")}</Typography.Text>
      <div className="divide-y divide-[var(--color-border)] rounded-base border border-[var(--color-border)]">
        {(["prompt", "skill", "tool"] as const).map((group) => {
          const items = groupComponents(group);
          return (
            <div
              key={group}
              className="grid grid-cols-[6rem_1fr_1fr] items-start gap-x-4 px-4 py-3"
            >
              <div className="font-medium">{e("group." + group)}</div>
              {items.map((id) => {
                const item = option(id);
                return (
                  <div
                    key={id}
                    className={items.length === 1 ? "col-span-2" : undefined}
                  >
                    {custom ? (
                      <Checkbox
                        checked={selected.includes(id)}
                        disabled={
                          !selected.includes(id) && item?.available === false
                        }
                        onChange={(ev) => toggle(id, ev.target.checked)}
                      >
                        {e(id)}
                      </Checkbox>
                    ) : (
                      e(id)
                    )}
                    {item && (
                      <div className={custom ? "mt-1 pl-6" : "mt-1"}>
                        <Typography.Text
                          type="secondary"
                          className="text-body-1"
                        >
                          {item.available
                            ? e("selectable", { count: item.target_count })
                            : e(item.reason || "none")}
                        </Typography.Text>
                      </div>
                    )}
                  </div>
                );
              })}
              {group === "skill" && (
                <Flex vertical gap={4} className="col-span-2 col-start-2 mt-3">
                  <Checkbox
                    checked={allowScripts}
                    onChange={(ev) =>
                      custom
                        ? toggle("skill_script", ev.target.checked)
                        : change({ allow_skill_script: ev.target.checked })
                    }
                  >
                    {e("allowScripts")}
                  </Checkbox>
                  <Typography.Text type="secondary">
                    {e("scriptHint")}
                  </Typography.Text>
                  {allowScripts && scripts?.reason && (
                    <Typography.Text type="warning">
                      {e(scripts.reason)}
                    </Typography.Text>
                  )}
                  {allowScripts &&
                    scripts?.targets?.map((item) => (
                      <span key={item.binding_id + item.field_path}>
                        {item.name} #{item.binding_id} · {item.field_path}
                      </span>
                    ))}
                </Flex>
              )}
              {group === "tool" && (
                <Flex vertical gap={4} className="col-span-2 col-start-2 mt-3">
                  <Checkbox
                    checked={allowPreset}
                    disabled={preset?.available === false && !allowPreset}
                    onChange={(ev) =>
                      custom
                        ? toggle("tool_config", ev.target.checked)
                        : change({ allow_tool_config: ev.target.checked })
                    }
                  >
                    {e(custom ? "tool_config" : "authorize")}
                  </Checkbox>
                  <Flex vertical gap={4} className="pl-6">
                    <Typography.Text type="secondary" className="text-body-1">
                      {e("toolConfigHint")}
                    </Typography.Text>
                    {preset?.reason && (
                      <Typography.Text type="secondary">
                        {e(preset.reason)}
                      </Typography.Text>
                    )}
                    {preset?.targets?.map((item) => (
                      <Flex
                        key={item.binding_id + item.field_path}
                        gap={12}
                        wrap
                      >
                        <span>
                          #{item.binding_id} · {item.field_path} ={" "}
                          {String(item.value)}
                        </span>
                        {item.min != null && item.max != null && (
                          <Typography.Text type="secondary">
                            {e("presetRange", { min: item.min, max: item.max })}
                          </Typography.Text>
                        )}
                      </Flex>
                    ))}
                  </Flex>
                </Flex>
              )}
            </div>
          );
        })}
      </div>
      {custom && !selected.length && (
        <Typography.Text type="warning">{e("emptyScope")}</Typography.Text>
      )}
    </Flex>
  );
}

export function StartTask({
  seed = {},
  onClose,
}: {
  seed?: StartValues;
  onClose: () => void;
}) {
  const e = useEvolutionText();
  const { scope } = useEvolutionAccess();
  const failure = useEvolutionError();
  const router = useRouter();
  const [value, set] = useState<StartValues>({
    scope_mode: "auto",
    allow_tool_config: false,
    max_rounds: 3,
    batch_size: 5,
    max_agent_runs: 100,
    ...seed,
  });
  const change = (patch: StartValues) =>
    set((v) => {
      const changed =
        ("agent_id" in patch && patch.agent_id !== v.agent_id) ||
        ("agent_version_no" in patch &&
          patch.agent_version_no !== v.agent_version_no);
      return {
        ...v,
        ...patch,
        ...(changed && {
          allow_skill_script: false,
          allow_tool_config: false,
          components: [],
        }),
      };
    });
  const [settled, settle] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => settle(value), 300);
    return () => clearTimeout(id);
  }, [value]);
  const trace = !!value.trace_sources;
  const cases = useSetCases(trace ? value.evaluation_set_id : undefined);
  const request = formRequest(value);
  const preview = useQuery({
    queryKey: ["evolution", ...scope, "preview", request],
    queryFn: ({ signal }) => service.preview(request!, signal),
    enabled: !!request && settled === value,
    retry: false,
    gcTime: 0,
  });
  const current =
    request && settled === value && !preview.isFetching && !preview.error
      ? preview.data
      : undefined;
  const create = useEvolutionMutation(service.start, ({ task_id }) => {
    onClose();
    router.push("/evolution/" + task_id);
  });
  const submit = () => {
    if (request && current?.can_start && !create.isPending)
      create.mutate({ ...request, config_digest: current.config_digest });
  };
  const uncovered =
    current && current.available_case_count != null
      ? Math.max(0, current.available_case_count - current.case_count)
      : undefined;
  const advanced = (
    <Flex vertical gap={16}>
      {!trace && <CoverageInput value={value} change={change} />}
      <Flex gap={16}>
        {(["max_rounds", "batch_size", "max_agent_runs"] as const).map((k) => (
          <label className="flex min-w-0 flex-1 flex-col gap-1.5" key={k}>
            {e(k)}
            <InputNumber
              className="w-full"
              min={1}
              precision={0}
              value={value[k]}
              onChange={(v) => change({ [k]: v ?? undefined })}
            />
          </label>
        ))}
      </Flex>
    </Flex>
  );
  return (
    <Drawer
      open
      size={700}
      title={e("new")}
      onClose={onClose}
      footer={
        <Flex justify="end" gap={16}>
          <Button onClick={onClose}>{e("cancel")}</Button>
          <Button
            type="primary"
            onClick={submit}
            loading={create.isPending}
            disabled={!current?.can_start}
          >
            {e("start")}
          </Button>
        </Flex>
      }
    >
      <Flex vertical gap={16}>
        <label className="flex flex-col gap-1.5">
          {e("name")}
          <Input
            value={value.title}
            maxLength={100}
            onChange={(ev) => change({ title: ev.target.value })}
          />
        </label>
        <AgentInputs
          value={value}
          change={change}
          readOnly={!!value.source_evaluation_id}
        />
        {trace ? (
          <Flex vertical gap={10}>
            <strong>
              {e("traceIssues")} · {value.trace_sources?.length}{" "}
              {e("diagnosis.sources")}
            </strong>
            {value.issues?.map((issue, i) => (
              <div key={i}>
                {issue.cause} → {issue.expected} · {issue.verification}
              </div>
            ))}
            <Checkbox
              checked={value.review_first}
              onChange={(ev) => change({ review_first: ev.target.checked })}
            >
              {e("reviewFirst")}
            </Checkbox>
            <Collapse
              size="small"
              items={[
                {
                  key: "validation",
                  label: e("optionalValidation"),
                  children: (
                    <EvaluationInputs
                      value={value}
                      change={change}
                      focusSelector={
                        <CaseInput
                          cases={cases}
                          label={e("targetCases")}
                          value={value.target_case_ids}
                          onChange={(ids) =>
                            change({
                              target_case_ids: ids.length ? ids : undefined,
                            })
                          }
                          maxCount={Math.max(0, (cases.data?.length ?? 0) - 1)}
                        />
                      }
                    />
                  ),
                },
              ]}
            />
          </Flex>
        ) : (
          <EvaluationInputs
            value={value}
            change={change}
            readOnly={!!value.source_evaluation_id}
            focusSelector={<FocusInput value={value} change={change} />}
          />
        )}
        <ScopePicker value={value} change={change} preview={current} />
        <label className="flex flex-col gap-1.5">
          {e("objective")}
          <Input.TextArea
            placeholder={e("objectiveHint")}
            value={value.objective}
            onChange={(ev) => change({ objective: ev.target.value })}
            rows={2}
          />
        </label>
        <Collapse
          size="small"
          items={[
            { key: "advanced", label: e("advanced"), children: advanced },
          ]}
        />
        {value.case_ids?.length === 0 && (
          <Alert type="warning" showIcon title={e("subsetEmpty")} />
        )}
        {preview.isFetching && <Spin />}
        {preview.error && (
          <Alert
            type="error"
            title={failure(preview.error)}
            action={
              <Button onClick={() => preview.refetch()}>{e("load")}</Button>
            }
          />
        )}
        {current && (
          <Alert
            type={current.can_start ? "success" : "warning"}
            showIcon
            title={e("preview")}
            description={
              <Flex vertical gap={4}>
                {trace ? (
                  <>
                    {current.matched_rule && (
                      <span>
                        {e("matchedRule")} · {current.matched_rule}
                      </span>
                    )}
                    {current.validation_missing?.map((k) => (
                      <span key={k}>{e(k)}</span>
                    ))}
                    {!!current.editable_targets?.length && (
                      <Collapse
                        size="small"
                        items={current.editable_targets.map((x, i) => ({
                          key: i,
                          label: [
                            e(x.component),
                            x.name,
                            x.binding_id,
                            x.field_path,
                          ]
                            .filter(Boolean)
                            .join(" · "),
                          children: (
                            <pre className="whitespace-pre-wrap break-words">
                              {x.value ?? "—"}
                            </pre>
                          ),
                        }))}
                      />
                    )}
                  </>
                ) : (
                  <>
                    <Space wrap size={[16, 2]}>
                      {current.source_case_count != null && (
                        <span>
                          {e("sourceCases")} {current.source_case_count}
                        </span>
                      )}
                      {current.available_case_count != null && (
                        <span>
                          {e("availableCases")} {current.available_case_count}
                        </span>
                      )}
                      <span>
                        {e("coveredCases")} {current.case_count}
                      </span>
                      {uncovered != null && (
                        <span>{e("notCovered", { count: uncovered })}</span>
                      )}
                    </Space>
                    {!!uncovered && (
                      <Typography.Text type="warning">
                        {e("notCoveredHint")}
                      </Typography.Text>
                    )}
                    {!!current.prefix_case_ids?.length && (
                      <Typography.Paragraph
                        className="!mb-0"
                        ellipsis={{ rows: 2, expandable: true }}
                      >
                        {e("prefixCases")}{" "}
                        {current.prefix_case_ids
                          .map((id) => "#" + id)
                          .join(", ")}
                      </Typography.Paragraph>
                    )}
                    <Space wrap size={[16, 2]}>
                      <span>
                        {e("baselineRuns")}{" "}
                        {current.baseline_runs ?? current.case_count}
                      </span>
                      {current.min_agent_runs != null && (
                        <span>
                          {e("minimumRuns")} {current.min_agent_runs}
                        </span>
                      )}
                      <span>
                        {e("estimatedRuns")} {current.run_estimate}
                      </span>
                      <strong>
                        {e("budgetLimit")}{" "}
                        {value.max_agent_runs ?? e("unlimited")}
                      </strong>
                    </Space>
                    <span>
                      Core · {current.core} · {current.runtime_build}
                    </span>
                  </>
                )}
                <Space wrap>
                  {e("available")}
                  {current.resolved_components.length
                    ? current.resolved_components.map((c) => (
                        <Tag key={c}>{e(c)}</Tag>
                      ))
                    : e("none")}
                </Space>
                {current.reasons.map((r) => (
                  <span key={r}>{e(r)}</span>
                ))}
              </Flex>
            }
          />
        )}
      </Flex>
    </Drawer>
  );
}
