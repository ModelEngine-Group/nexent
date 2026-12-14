// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import Link from "next/link";
import { lazy, Suspense, useState, useEffect, useContext } from "react";
import {
  Alert,
  App,
  Button,
  Flex,
  Form,
  Input,
  InputNumber,
  Modal,
  Radio,
  Space,
} from "antd";
import {
  useEvolutionText,
  useEvolutionAccess,
  WorkbenchRefresh,
  useEvolutionMutation,
} from "@/hooks/evolution/useEvolution";
import { evolutionService } from "@/services/evolutionService";
import { canPublish, validGroups, unboundSkill } from "@/lib/evolution";
import { VALIDATION_GROUPS } from "@/const/evolution";

import { skillDraftValue } from "@/lib/skillCreationDraft";
import type { SkillFormData, SkillFileContent } from "@/types/skill";
import type {
  CaseGroups,
  CandidateInput,
  EvolutionCandidate,
  EvolutionTask,
  FieldValue,
  StartValues,
  Target,
  SkillValue,
} from "@/types/evolution";
import {
  AgentInputs,
  EvaluationInputs,
  CaseInput,
  useSetCases,
} from "./Inputs";
import { Diff, Verification } from "./Evidence";

const SkillDraftPanel = lazy(
  () => import("@/components/skill/SkillDraftPanel")
);

interface ActionProps {
  task: EvolutionTask;
  candidate: EvolutionCandidate;
  label: string;
  onSelect: (id: number) => void;
  resumeSet?: number;
}

export function releaseTarget(
  task: EvolutionTask,
  c: EvolutionCandidate
): Target | undefined {
  if (c.approved_target || c.target) return c.approved_target ?? c.target;
  const version = task.base_version ?? task.agent_version_no;
  if (!version || !task.agent_id || task.kind !== "offline") return;
  const binding = c.cumulative_diff.find((d) => d.skill_id)?.binding_id;
  return {
    kind: "agent_version",
    agent_id: task.agent_id,
    base_version: version,
    ...(binding ? { binding_id: binding } : {}),
  };
}
function SkillEditor({
  initial,
  save,
  pending,
}: {
  initial: SkillValue;
  save: (value: FieldValue) => void;
  pending: boolean;
}) {
  const [form] = Form.useForm<SkillFormData>();
  const [tabs, setTabs] = useState<SkillFileContent[]>([
    { path: "SKILL.md", content: initial.content },
  ]);
  const [active, setActive] = useState("SKILL.md");
  const e = useEvolutionText();
  useEffect(() => form.setFieldsValue(initial), [initial, form]);
  return (
    <>
      <div className="h-[55vh] overflow-auto">
        <Suspense>
          <SkillDraftPanel
            form={form}
            skillTabs={tabs}
            setSkillTabs={setTabs}
            activeSkillTab={active}
            setActiveSkillTab={setActive}
            fixedFiles
          />
        </Suspense>
      </div>
      <Flex justify="end">
        <Button
          type="primary"
          loading={pending}
          disabled={!tabs[0]?.content.trim()}
          onClick={async () => {
            const data = await form.validateFields().catch(() => null);
            if (data) save(skillDraftValue(data, tabs));
          }}
        >
          {e("save")}
        </Button>
      </Flex>
    </>
  );
}
function ValidationForm({
  task,
  candidate: c,
  resumeSet,
  submit,
  pending,
}: Pick<ActionProps, "task" | "candidate" | "resumeSet"> & {
  submit: (input: CandidateInput) => void;
  pending: boolean;
}) {
  const e = useEvolutionText();
  const access = useEvolutionAccess();
  const source = task.source_summary;
  const mount = source?.conversation_id && source.workbench_version != null;
  const [chooseWorkbench, setWorkbench] = useState(
    c.target ? c.target.kind === "workbench_mount" : !!mount
  );
  const [values, setValues] = useState<StartValues>({
    agent_id: c.target?.agent_id ?? task.agent_id,
    agent_version_no:
      c.target?.base_version ?? task.agent_version_no ?? task.base_version,
    evaluation_set_id: resumeSet ?? c.validation?.evaluation_set_id,
    primary_evaluator_id: c.validation?.primary_evaluator_id,
    required_evaluator_ids: c.validation?.required_evaluator_ids,
  });
  const newSet = !!resumeSet && resumeSet !== c.validation?.evaluation_set_id;
  const [groups, setGroups] = useState<Partial<CaseGroups>>(
    newSet ? {} : (c.validation?.case_groups ?? {})
  );
  const [targetCases, setTargetCases] = useState<number[]>(
    newSet ? [] : (c.validation?.target_ids ?? [])
  );
  const offline = task.kind === "offline";
  const isNew =
    c.delta.component === "new_skill" ||
    (typeof c.delta.after === "object" && !!c.delta.after);
  const workbench = isNew ? chooseWorkbench : !!mount;
  const cases = useSetCases(offline ? undefined : values.evaluation_set_id);
  const limit = Math.max(0, (cases.data?.length ?? 0) - 1);
  const target: Target | undefined = offline
    ? releaseTarget(task, c)
    : workbench
      ? {
          kind: "workbench_mount",
          conversation_id: source?.conversation_id,
          expected_version: source?.workbench_version,
          skill_id: c.delta.skill_id,
        }
      : {
          kind: "agent_version",
          agent_id: values.agent_id,
          base_version: values.agent_version_no,
          binding_id: c.delta.binding_id,
        };
  const ready =
    !!target &&
    (offline ||
      ((workbench || !!(target.agent_id && target.base_version)) &&
        !!values.primary_evaluator_id &&
        !!values.evaluation_set_id &&
        (isNew
          ? validGroups(groups)
          : !!targetCases.length && targetCases.length <= limit)));
  const change = (patch: StartValues) => {
    if ("evaluation_set_id" in patch) {
      setGroups({});
      setTargetCases([]);
    }
    setValues((v) => ({ ...v, ...patch }));
  };
  return (
    <Flex vertical gap={14}>
      <Alert type="info" title={e("validateHint")} />
      {!offline && (
        <>
          <strong>{e("approvalTarget")}</strong>
          {!!mount && !isNew && (
            <span>
              {e("workbench_mount")} #{source.conversation_id}
            </span>
          )}
          {!!mount && isNew && (
            <Radio.Group
              value={workbench}
              onChange={(ev) => setWorkbench(ev.target.value)}
              options={[
                { label: e("workbench_mount"), value: true },
                { label: e("agent_version"), value: false },
              ]}
            />
          )}
          {!workbench && (
            <AgentInputs value={values} change={change} readOnly={!isNew} />
          )}
          <EvaluationInputs value={values} change={change} />
          {access.evaluation && (
            <Link
              href={
                "/evaluation?tab=sets" +
                (values.evaluation_set_id
                  ? "&set=" + values.evaluation_set_id
                  : "") +
                (access.center
                  ? "&evolutionTask=" +
                    task.task_id +
                    "&candidate=" +
                    c.candidate_id
                  : "")
              }
              target={access.center ? undefined : "_blank"}
            >
              {e("supplementCases")}
            </Link>
          )}
          {isNew ? (
            <>
              <span>{e("jointHint")}</span>
              {VALIDATION_GROUPS.map((key) => (
                <CaseInput
                  key={key}
                  cases={cases}
                  label={e(key)}
                  value={groups[key]}
                  onChange={(ids) =>
                    setGroups((prev) => ({ ...prev, [key]: ids }))
                  }
                />
              ))}
            </>
          ) : (
            <>
              <CaseInput
                cases={cases}
                label={e("targetCases")}
                value={targetCases}
                maxCount={limit}
                onChange={setTargetCases}
              />
              <span className="text-xs text-[var(--color-text-secondary)]">
                {e("controlHint")}
              </span>
            </>
          )}
        </>
      )}
      <Button
        type="primary"
        disabled={!ready}
        loading={pending}
        onClick={() =>
          submit(
            offline
              ? { target }
              : {
                  target,
                  evaluation_set_id: values.evaluation_set_id,
                  primary_evaluator_id: values.primary_evaluator_id,
                  required_evaluator_ids: values.required_evaluator_ids || [],
                  ...(isNew
                    ? { case_groups: groups as CaseGroups }
                    : { target_case_ids: targetCases }),
                }
          )
        }
      >
        {e("validate")}
      </Button>
    </Flex>
  );
}
export function CandidateActions({
  task,
  candidate: c,
  label,
  onSelect,
  resumeSet,
}: ActionProps) {
  const e = useEvolutionText();
  const { message } = App.useApp();
  const [action, setAction] = useState<
    "approve" | "reject" | "publish" | "revisions" | "validate"
  >();
  const [value, setValue] = useState(c.delta.after);
  const [note, setNote] = useState("");
  const target = releaseTarget(task, c);
  const refreshWorkbench = useContext(WorkbenchRefresh);
  const request = useEvolutionMutation(
    (input: CandidateInput) =>
      evolutionService.candidateAction(c, action!, input),
    (r) => {
      if (action === "revisions" && r.candidate_id) onSelect(r.candidate_id);
      if (unboundSkill(r.release)) {
        message.warning(e("notBound") + " #" + r.release?.skill_id);
      } else {
        message.success(
          e(action === "approve" ? "approveSuccess" : "writeSuccess")
        );
        if (
          action === "publish" &&
          r.release?.workbench_version &&
          target?.conversation_id
        ) {
          void refreshWorkbench?.(target.conversation_id).catch(() =>
            message.warning(e("refreshWorkbench"))
          );
        }
      }
      setAction(undefined);
    },
    ["agentVersions", "agentVersionDetail", "skills"]
  );
  const busy = request.isPending;
  const cancel = () => setAction(undefined);
  const publishLabel = e(
    target?.kind === "workbench_mount" ? "mount" : "publish"
  );
  const titles = {
    approve: e("confirmApprove"),
    reject: e("reject"),
    publish: publishLabel,
    revisions: e("edit"),
    validate: e("validate"),
  };
  const allows = (key: string) =>
    !c.release?.skill_id &&
    !c.release?.agent_version_no &&
    c.actions?.some((a) => a === key);
  const submit = (payload: CandidateInput) => request.mutate(payload);
  return (
    <Space wrap>
      {allows("reject") && (
        <Button
          type="text"
          danger
          disabled={busy}
          onClick={() => setAction("reject")}
        >
          {e("reject")}
        </Button>
      )}
      {allows("revise") && c.delta.after != null && (
        <Button disabled={busy} onClick={() => setAction("revisions")}>
          {e("edit")}
        </Button>
      )}
      {allows("validate") && (
        <Button
          type="primary"
          disabled={busy}
          onClick={() => setAction("validate")}
        >
          {e("validate")}
        </Button>
      )}
      {allows("approve") &&
        target &&
        c.status === "VALIDATED" &&
        !task.approved_candidate_id && (
          <Button
            type="primary"
            disabled={busy}
            onClick={() => setAction("approve")}
          >
            {e("approve")} {label}
          </Button>
        )}
      {canPublish(c, task.approved_candidate_id) && (
        <Button
          type="primary"
          disabled={busy}
          onClick={() => setAction("publish")}
        >
          {publishLabel}
        </Button>
      )}
      {action && (
        <Modal
          open
          centered
          width={action === "validate" ? 640 : 860}
          title={titles[action] + " · " + label}
          styles={{ body: { maxHeight: "68vh", overflowY: "auto" } }}
          onCancel={cancel}
          cancelText={e("revert")}
          confirmLoading={busy}
          okButtonProps={{ danger: action === "reject" }}
          okText={titles[action]}
          onOk={() =>
            submit(
              action === "reject"
                ? { reason: note }
                : {
                    target,
                    ...(action === "approve" ? { release_note: note } : {}),
                  }
            )
          }
          footer={
            action === "validate" || action === "revisions" ? null : undefined
          }
        >
          {action === "validate" ? (
            <ValidationForm
              task={task}
              candidate={c}
              resumeSet={resumeSet}
              pending={busy}
              submit={submit}
            />
          ) : action === "revisions" ? (
            <Flex vertical gap={14}>
              <Alert type="info" title={e("validationHint")} />
              {value && typeof value === "object" ? (
                <SkillEditor
                  initial={value}
                  save={(v) => submit({ value: v })}
                  pending={busy}
                />
              ) : (
                <>
                  {typeof value === "number" ? (
                    <InputNumber
                      value={value}
                      onChange={(v) => v != null && setValue(v)}
                    />
                  ) : typeof value === "boolean" ? (
                    <Radio.Group
                      value={value}
                      onChange={(ev) => setValue(ev.target.value)}
                      options={[
                        { value: true, label: "true" },
                        { value: false, label: "false" },
                      ]}
                    />
                  ) : (
                    <Input.TextArea
                      rows={10}
                      value={value ?? ""}
                      onChange={(ev) => setValue(ev.target.value)}
                    />
                  )}
                  <Button
                    type="primary"
                    loading={busy}
                    disabled={!String(value ?? "").trim()}
                    onClick={() => submit({ value })}
                  >
                    {e("save")}
                  </Button>
                </>
              )}
            </Flex>
          ) : (
            <Flex vertical gap={12}>
              <Alert
                type={action === "reject" ? "warning" : "info"}
                title={e(
                  action === "approve"
                    ? "approveHint"
                    : action === "publish"
                      ? "publishHint"
                      : "alertReject"
                )}
              />
              {action !== "reject" && target && (
                <>
                  <strong>
                    {e("approvalTarget")} · {e(target.kind)}{" "}
                    {target.kind === "agent_version"
                      ? "#" + target.agent_id + " · v" + target.base_version
                      : "#" +
                        target.conversation_id +
                        " · " +
                        target.expected_version}
                  </strong>
                  <Verification validation={c.validation} reason={c.reason} />
                  <Diff changes={c.cumulative_diff} left="B0" right={label} />
                </>
              )}
              {action !== "publish" && (
                <Input
                  placeholder={e(action === "approve" ? "note" : "reason")}
                  value={note}
                  onChange={(ev) => setNote(ev.target.value)}
                />
              )}
            </Flex>
          )}
        </Modal>
      )}
    </Space>
  );
}
