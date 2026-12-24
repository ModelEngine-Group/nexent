// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import {
  Button,
  Checkbox,
  Empty,
  Flex,
  Input,
  Popover,
  Radio,
  Tag,
  Typography,
} from "antd";
import { useTranslation } from "react-i18next";
import { formatTraceTime } from "@/lib/trajectory";
import { reviewKey } from "@/lib/trajectoryRounds";
import type { useStepSearch } from "@/hooks/trajectory/useStepSearch";
import type { Source } from "@/types/evolution";
import type {
  MatchedStep,
  StepSearchHit,
  StepVerification,
} from "@/types/trajectory";
import { AgentVersion } from "./AgentVersion";
import { TrajectoryStatus } from "./TrajectoryPresentation";

type Investigation = ReturnType<typeof useStepSearch>;

function VerifyReply({
  source,
  value,
  save,
  disabled,
}: {
  source: Source;
  value?: StepVerification;
  save: Investigation["review"];
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<StepVerification>({
    outcome: "unknown",
    reason: "",
  });
  return (
    <Popover
      trigger="click"
      open={open}
      onOpenChange={(visible) => {
        setOpen(visible);
        setDraft(value ?? { outcome: "unknown", reason: "" });
      }}
      title={t("trajectory.stepSearch.verify")}
      content={
        <Flex vertical gap={12} className="w-80 max-w-[75vw]">
          <Typography.Text type="secondary">
            {t("trajectory.stepSearch.private")}
          </Typography.Text>
          <Radio.Group
            value={draft.outcome}
            options={["unknown", "passed", "failed"].map((outcome) => ({
              value: outcome,
              label: t(`trajectory.stepSearch.${outcome}`),
            }))}
            onChange={({ target }) =>
              setDraft({ ...draft, outcome: target.value })
            }
          />
          <Input.TextArea
            aria-label={t("trajectory.stepSearch.reason")}
            placeholder={t("trajectory.stepSearch.reason")}
            value={draft.reason}
            rows={3}
            disabled={draft.outcome === "unknown"}
            onChange={(e) => setDraft({ ...draft, reason: e.target.value })}
          />
          <Button
            type="primary"
            disabled={
              disabled || (draft.outcome !== "unknown" && !draft.reason.trim())
            }
            onClick={() => {
              save(source, draft);
              setOpen(false);
            }}
          >
            {t("trajectory.stepSearch.save")}
          </Button>
        </Flex>
      }
    >
      <Button size="small" disabled={disabled}>
        {t("trajectory.stepSearch.verdict")} ·{" "}
        {t(`trajectory.stepSearch.${value?.outcome ?? "unknown"}`)}
      </Button>
    </Popover>
  );
}

function StepRow({ step, open }: { step: MatchedStep; open: () => void }) {
  const { t } = useTranslation();
  const repeated =
    step.dispatched &&
    step.same_target === true &&
    step.parameters_changed === false &&
    step.result_changed === false;
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1 py-1">
      <Button type="link" size="small" onClick={open}>
        {t("trajectory.stepSearch.step", { number: step.step_order + 1 })}
      </Button>
      <code className="max-w-full break-all">{step.tool_name}</code>
      <AgentVersion version={step.agent_version_no} />
      {!step.dispatched ? (
        <Tag color="warning">{t("trajectory.stepSearch.rejected")}</Tag>
      ) : step.step_status === "unknown" ? (
        <Tag>{t("trajectory.stepSearch.unknown")}</Tag>
      ) : (
        <TrajectoryStatus status={step.step_status} />
      )}
      {step.recovered_by && (
        <Tag
          color="success"
          className="max-w-full !whitespace-normal break-all"
        >
          {t("trajectory.stepSearch.recoveredBy", { node: step.recovered_by })}
        </Tag>
      )}
      {repeated && <Tag>{t("trajectory.stepSearch.repeated")}</Tag>}
      {step.parameters_changed && <Tag>{t("evolution.parametersChanged")}</Tag>}
      {step.result_changed && <Tag>{t("evolution.resultChanged")}</Tag>}
      {!step.evidence_complete && (
        <Tag color="warning">{t("trajectory.stepSearch.incomplete")}</Tag>
      )}
      <Typography.Text type="secondary" className="ml-auto text-xs">
        {formatTraceTime(step.started_at)}
      </Typography.Text>
    </li>
  );
}

export function StepSearchResults({
  state,
  open,
}: {
  state: Investigation;
  open: (run: StepSearchHit, step: MatchedStep) => void;
}) {
  const { t } = useTranslation();
  const { page, selected, toggle, busy, reviews, review } = state;
  if (!page) return null;
  if (!page.items.length)
    return (
      <Empty
        description={t(
          page.coverage === "partial"
            ? "trajectory.stepSearch.pending"
            : "trajectory.stepSearch.empty"
        )}
      />
    );
  return (
    <div className="divide-y divide-[var(--color-border-separator)]">
      {page.items.map((run) => {
        const reply = run.reply_source;
        return (
          <section key={run.trajectory_id} className="py-4">
            <Flex align="center" wrap gap={8}>
              <Checkbox
                checked={selected.has(run.trajectory_id)}
                disabled={busy}
                onChange={() => toggle(run)}
              >
                <strong>
                  {t("trajectory.stepSearch.run", {
                    id: run.conversation_id,
                    turn: run.turn_no,
                  })}
                </strong>
              </Checkbox>
              <TrajectoryStatus status={run.execution_status ?? run.status} />
              <Typography.Text type="secondary">
                {reply
                  ? t("trajectory.stepSearch.reply", {
                      id: reply.assistant_message_id,
                      runs: run.reply_execution_count,
                    })
                  : t("trajectory.stepSearch.unlinked")}
              </Typography.Text>
              {reply && (
                <>
                  <Tag>
                    {t(
                      `trajectory.stepSearch.rating.${run.opinion_flag || "none"}`
                    )}
                  </Tag>
                  <VerifyReply
                    source={reply}
                    value={reviews.get(reviewKey(reply))}
                    save={review}
                    disabled={busy}
                  />
                </>
              )}
            </Flex>
            <ul className="mt-2 pl-5">
              {run.steps.map((step) => (
                <StepRow
                  key={step.node_id}
                  step={step}
                  open={() => open(run, step)}
                />
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
