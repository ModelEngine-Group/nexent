// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import {
  Alert,
  Button,
  DatePicker,
  Drawer,
  Flex,
  Input,
  InputNumber,
  Select,
  Spin,
  Typography,
} from "antd";
import { ChevronLeft, ChevronRight, Search } from "lucide-react";
import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import dayjs, { type Dayjs } from "dayjs";
import utc from "dayjs/plugin/utc";
import timezone from "dayjs/plugin/timezone";

import { useOptionalDiagnosis } from "@/hooks/evolution/diagnosis";
import { useEvolutionAccess } from "@/hooks/evolution/useEvolution";
import { useStepSearch } from "@/hooks/trajectory/useStepSearch";
import type { ExecutionSource, StepReference } from "@/types/evolution";
import type {
  StepSearchFilters,
  StepSearchOrigin,
  TrajectoryListState,
} from "@/types/trajectory";
import { ExecutionDrawer } from "./TrajectoryDrawer";
import { StepSearchResults } from "./StepSearchResults";
import { TrajectoryError } from "./TrajectoryFeedback";

dayjs.extend(utc);
dayjs.extend(timezone);

function toInstant(value: Dayjs) {
  return dayjs
    .tz(value.format("YYYY-MM-DD HH:mm:ss"), "Asia/Shanghai")
    .toISOString();
}

function SearchFilters({
  initial,
  apply,
  busy,
}: {
  initial: StepSearchFilters;
  apply: (filters: StepSearchFilters) => void;
  busy: boolean;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState(initial);
  const invalid =
    !draft.tool_name.trim() ||
    Date.parse(draft.started_from) >= Date.parse(draft.started_to);
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        if (!invalid && !busy) apply(draft);
      }}
    >
      <Flex gap={12} align="end" wrap>
        <label className="flex flex-col gap-1">
          {t("trajectory.stepSearch.agent")}
          <Input
            aria-label={t("trajectory.stepSearch.agent")}
            className="!w-24"
            value={draft.agent_id}
            readOnly
          />
        </label>
        <label className="flex flex-col gap-1">
          {t("trajectory.stepSearch.version")}
          <InputNumber
            min={0}
            max={2147483647}
            precision={0}
            placeholder={t("trajectory.stepSearch.anyVersion")}
            aria-label={t("trajectory.stepSearch.version")}
            value={draft.agent_version_no}
            onChange={(value) =>
              setDraft({ ...draft, agent_version_no: value })
            }
          />
        </label>
        <label className="flex flex-col gap-1">
          {t("trajectory.kinds.tool")}
          <Input
            value={draft.tool_name}
            maxLength={256}
            onChange={(e) => setDraft({ ...draft, tool_name: e.target.value })}
          />
        </label>
        <label className="flex flex-col gap-1">
          {t("trajectory.stepSearch.behaviorLabel")}
          <Select
            aria-label={t("trajectory.stepSearch.behaviorLabel")}
            className="min-w-40"
            value={draft.behavior}
            onChange={(value) => setDraft({ ...draft, behavior: value })}
            options={["all", "rejected", "failed", "recovered", "repeated"].map(
              (value) => ({
                value,
                label: t(`trajectory.stepSearch.behavior.${value}`),
              })
            )}
          />
        </label>
        <div className="flex max-w-full flex-col gap-1">
          <span>{t("trajectory.stepSearch.interval")}</span>
          <DatePicker.RangePicker
            showTime
            allowClear={false}
            value={[
              dayjs(draft.started_from).tz("Asia/Shanghai"),
              dayjs(draft.started_to).tz("Asia/Shanghai"),
            ]}
            onChange={(range) => {
              if (range?.[0] && range[1])
                setDraft({
                  ...draft,
                  started_from: toInstant(range[0]),
                  started_to: toInstant(range[1]),
                });
            }}
          />
        </div>
        <Button
          type="primary"
          htmlType="submit"
          disabled={invalid}
          loading={busy}
          icon={<Search size={14} />}
        >
          {t("trajectory.stepSearch.search")}
        </Button>
      </Flex>
    </form>
  );
}

export function StepSearchDrawer({
  origin,
  remember,
  onClose,
}: {
  origin: StepSearchOrigin;
  remember?: (chosen: TrajectoryListState["chosen"]) => TrajectoryListState;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const router = useRouter();
  const access = useEvolutionAccess();
  const diagnosis = useOptionalDiagnosis();
  const state = useStepSearch(origin.target, origin.startedAt);
  const { page, filters, busy, pageNumber, sources, reviews, error } = state;
  const [reference, setReference] = useState<ExecutionSource & StepReference>();
  const replies = sources.filter(
    (item) => "assistant_message_id" in item
  ).length;
  const failed = [...reviews.values()].filter(
    ({ outcome }) => outcome === "failed"
  ).length;
  return (
    <Drawer
      open
      title={t("trajectory.stepSearch.title")}
      size="min(1080px, 98vw)"
      onClose={onClose}
      footer={
        <Flex align="center" justify="space-between" gap={12} wrap>
          <Typography.Text>
            {t("trajectory.stepSearch.selection", {
              runs: state.selected.size,
              replies,
              single: sources.length - replies,
            })}
          </Typography.Text>
          <Flex gap={8} wrap>
            <Button onClick={onClose}>
              {t("trajectory.stepSearch.cancel")}
            </Button>
            {diagnosis && access.observe && access.evaluation && (
              <Button
                type="primary"
                disabled={busy || !sources.length || sources.length > 2000}
                title={
                  sources.length > 2000
                    ? t("evolution.diagnosisLimit")
                    : undefined
                }
                onClick={() =>
                  state.confirm((refs) => {
                    diagnosis.select(
                      refs,
                      remember?.(refs.map((source) => ({ source })))
                    );
                    onClose();
                    router.push("/evaluation?tab=diagnosis");
                  })
                }
              >
                {t("trajectory.stepSearch.confirm")}
              </Button>
            )}
          </Flex>
        </Flex>
      }
    >
      <Flex vertical gap={16}>
        <SearchFilters initial={filters} apply={state.apply} busy={busy} />
        <Typography.Text type="secondary">
          {t("trajectory.stepSearch.hint")}
        </Typography.Text>
        {error != null &&
          (state.stale ? (
            <Alert
              type="warning"
              showIcon
              title={t("trajectory.stepSearch.stale")}
              action={
                <Button onClick={() => state.apply(filters)}>
                  {t("trajectory.refreshData")}
                </Button>
              }
            />
          ) : (
            <TrajectoryError error={error} retry={() => state.apply(filters)} />
          ))}
        {page?.coverage === "partial" && (
          <Alert
            type="warning"
            showIcon
            title={t("trajectory.stepSearch.partial")}
          />
        )}
        {page && (
          <Flex align="center" justify="space-between" gap={8} wrap>
            <Typography.Text strong>
              {t("trajectory.stepSearch.counts", {
                runs: page.execution_count,
                steps: page.step_count,
                calls: page.dispatch_count,
                replies: page.reply_count,
                independent: page.unlinked_execution_count,
              })}
            </Typography.Text>
            <Typography.Text type="secondary">
              {t("trajectory.stepSearch.reviews", {
                reviewed: reviews.size,
                failed,
              })}
            </Typography.Text>
          </Flex>
        )}
        <Spin spinning={busy}>
          <StepSearchResults
            state={state}
            open={(run, step) =>
              setReference({
                conversation_id: run.conversation_id,
                trajectory_id: run.trajectory_id,
                node_id: step.node_id,
                trace_id: step.trace_id,
                span_id: step.span_id,
              })
            }
          />
        </Spin>
        {page && (page.next_cursor || pageNumber > 1) && (
          <Flex gap={12} justify="end" align="center">
            <Button
              icon={<ChevronLeft size={14} />}
              disabled={busy || pageNumber < 2}
              onClick={state.previous}
            >
              {t("trajectory.stepSearch.previous")}
            </Button>
            <span>{pageNumber}</span>
            <Button
              icon={<ChevronRight size={14} />}
              disabled={busy || !page.next_cursor}
              onClick={state.next}
            >
              {t("trajectory.stepSearch.next")}
            </Button>
          </Flex>
        )}
        {reference && (
          <ExecutionDrawer
            reference={reference}
            returnLabel={t("trajectory.stepSearch.return")}
            onClose={() => {
              setReference(undefined);
              void state.recheck();
            }}
          />
        )}
      </Flex>
    </Drawer>
  );
}
