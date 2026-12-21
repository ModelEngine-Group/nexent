// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState, useRef, useEffect, useId } from "react";
import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import { useOptionalDiagnosis } from "@/hooks/evolution/diagnosis";
import {
  Button,
  Checkbox,
  DatePicker,
  Select,
  Flex,
  App,
  Tag,
  Tooltip,
} from "antd";
import dayjs, { type Dayjs } from "dayjs";
import {
  useEvolutionText,
  useEvolutionAccess,
} from "@/hooks/evolution/useEvolution";
import { trajectoryService } from "@/services/trajectoryService";
import { sourceKey, mergeSelection } from "@/lib/evolution";
import type {
  TraceSegment,
  TraceSource,
  TraceSelection,
  Source,
  StartValues,
} from "@/types/evolution";
import type {
  RecordsPage,
  RecordsRequest,
  TrajectoryFilters,
  TrajectoryRecord,
  TrajectoryListState,
} from "@/types/trajectory";
import { StartTask } from "@/components/evolution/StartTask";
import { TraceImport, downloadJson } from "@/components/evolution/TraceImport";
import { AgentVersion } from "./AgentVersion";

export function ReplyFilters({
  value,
  versions,
  change,
}: {
  value: TrajectoryFilters;
  versions: number[];
  change: (next: TrajectoryFilters) => void;
}) {
  const e = useEvolutionText();
  const { message } = App.useApp();
  const { t } = useTranslation();
  const rangeId = useId();
  const start = value.reply_started_from
    ? dayjs(value.reply_started_from)
    : null;
  const end = value.reply_started_to ? dayjs(value.reply_started_to) : null;
  // RangePicker waits for both fields before onChange. A confirmed single bound is also a filter.
  const draft = useRef<[Dayjs | null, Dayjs | null]>([start, end]);
  const [reset, setReset] = useState(0);
  const setTime = (from: Dayjs | null, to: Dayjs | null) => {
    if (from && to && from.isAfter(to)) {
      message.warning(e("invalidReplyRange"));
      draft.current = [start, end];
      setReset((key) => key + 1);
      return;
    }
    if (
      from?.valueOf() === start?.valueOf() &&
      to?.valueOf() === end?.valueOf()
    )
      return;
    change({
      ...value,
      reply_started_from: from?.toISOString(),
      reply_started_to: to?.toISOString(),
    });
  };
  return (
    <>
      <label>
        <span className="sr-only">{e("executionVersion")}</span>
        <Select
          allowClear
          aria-label={e("executionVersion")}
          disabled={!value.agent_id}
          placeholder={e("executionVersion")}
          title={!value.agent_id ? e("pickAgent") : undefined}
          value={value.agent_version_no}
          options={versions.map((v) => ({
            value: v,
            label: <AgentVersion version={v} />,
          }))}
          onChange={(agent_version_no) =>
            change({ ...value, agent_version_no })
          }
        />
      </label>
      <label>
        <span className="sr-only">{e("replyStatus")}</span>
        <Select
          allowClear
          aria-label={e("replyStatus")}
          placeholder={e("replyStatus")}
          value={value.reply_status}
          options={["success", "error", "cancelled", "partial"].map(
            (status) => ({
              value: status,
              label: t("trajectory.availability." + status),
            })
          )}
          onChange={(reply_status) => change({ ...value, reply_status })}
        />
      </label>
      <label>
        <span className="sr-only">{e("opinion")}</span>
        <Select
          allowClear
          aria-label={e("opinion")}
          placeholder={e("allOpinions")}
          value={value.opinion}
          options={["Y", "N", "none"].map((o) => ({
            value: o,
            label: e(o === "none" ? "noneFeedback" : o),
          }))}
          onChange={(opinion) => change({ ...value, opinion })}
        />
      </label>
      <label>
        <span className="sr-only">{e("comment")}</span>
        <Select
          allowClear
          aria-label={e("comment")}
          placeholder={e("allComments")}
          value={value.has_comment}
          options={[true, false].map((b) => ({
            label: e(b ? "hasComment" : "noComment"),
            value: b,
          }))}
          onChange={(has_comment) => change({ ...value, has_comment })}
        />
      </label>
      <div className="trajectory-reply-time">
        <label className="sr-only" htmlFor={rangeId + "-start"}>
          {e("replyFrom")}
        </label>
        <label className="sr-only" htmlFor={rangeId + "-end"}>
          {e("replyTo")}
        </label>
        <DatePicker.RangePicker
          key={reset}
          id={{ start: rangeId + "-start", end: rangeId + "-end" }}
          showTime
          order={false}
          allowEmpty={[true, true]}
          placeholder={[e("replyFrom"), e("replyTo")]}
          value={[start, end]}
          onOpenChange={(open) => {
            if (open) draft.current = [start, end];
          }}
          onCalendarChange={(dates) => {
            draft.current = [dates[0] ?? null, dates[1] ?? null];
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.nativeEvent.isComposing)
              setTime(...draft.current);
          }}
          onOk={(dates) => setTime(dates[0] ?? null, dates[1] ?? null)}
          onChange={(dates) => {
            if (!dates) setTime(null, null);
          }}
        />
      </div>
    </>
  );
}

function execution(row: TrajectoryRecord, segment: TraceSegment) {
  return {
    ...segment,
    source: {
      conversation_id: Number(row.conversation_id),
      trajectory_id: segment.trajectory_id,
    },
  };
}
function readable(segment: TraceSegment) {
  return ["success", "error", "cancelled", "partial"].includes(segment.status);
}
function selectable(row: TrajectoryRecord): TraceSelection[] {
  return [
    ...(row.matched_replies ?? []).filter(
      (reply) => !reply.segments || reply.segments.every(readable)
    ),
    ...(row.independent_executions ?? [])
      .filter(readable)
      .map((segment) => execution(row, segment)),
  ];
}

export function useReplySelection(
  params: RecordsRequest,
  page: RecordsPage | undefined,
  saved: TrajectoryListState | undefined,
  remember: (chosen: TrajectoryListState["chosen"]) => TrajectoryListState
) {
  const [chosen, choose] = useState<TrajectoryListState["chosen"]>(
    saved?.chosen ?? []
  );
  const { t } = useTranslation();
  const filtered = [
    params.opinion,
    params.has_comment,
    params.reply_started_from,
    params.reply_started_to,
    params.agent_version_no,
    params.reply_status,
  ].some((v) => v != null);

  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  const e = useEvolutionText();
  const { modal, message } = App.useApp();
  const count = page?.matched_reply_count ?? 0;
  const total = count + (page?.independent_execution_count ?? 0);
  const selected = new Set(chosen.map((r) => sourceKey(r.source)));
  const toggle = (rows: TraceSelection[], checked: boolean) =>
    choose((prev) =>
      mergeSelection(
        prev,
        rows.map(({ source }) => ({ source })),
        checked
      )
    );
  const check = (rows: TraceSelection[], label: string) => {
    const checked = rows.filter((row) =>
      selected.has(sourceKey(row.source))
    ).length;
    return (
      <Checkbox
        aria-label={label}
        onClick={(e) => e.stopPropagation()}
        disabled={!rows.length || busy}
        checked={!!checked && checked === rows.length}
        indeterminate={checked > 0 && checked < rows.length}
        onChange={(ev) => toggle(rows, ev.target.checked)}
      />
    );
  };
  const collect = async (exportFile: boolean) => {
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    setBusy(true);
    try {
      // Keep only references across navigation. Re-read authorized summaries for export.
      const summaries = new Map<string, TraceSelection>();
      let offset = 0;
      for (let i = 1; i === 1 || offset < (page?.total || 0); i++) {
        const result = await trajectoryService.records(
          { ...params, page: i, page_size: 20 },
          request.signal
        );
        request.signal.throwIfAborted();
        if (!result.items.length || result.total !== page?.total)
          throw new Error("snapshot_reset");
        offset += result.items.length;
        for (const item of result.items) {
          const candidates = selectable(item);
          if (exportFile && selected.size) {
            for (const reply of item.matched_replies ?? []) {
              for (const segment of reply.segments ?? []) {
                if (readable(segment))
                  candidates.push(execution(item, segment));
              }
            }
          }
          for (const entry of candidates) {
            const key = sourceKey(entry.source);
            if (!exportFile || !selected.size || selected.has(key))
              summaries.set(key, entry);
          }
        }
        if (exportFile && selected.size && summaries.size === selected.size)
          break;
      }
      if (request.signal.aborted) return;
      const rows = [...summaries.values()];
      if (exportFile) {
        if (selected.size && rows.length !== selected.size)
          throw new Error("snapshot_reset");
        downloadJson("trace-replies", rows);
      } else
        choose((prev) =>
          mergeSelection(
            prev,
            rows.map(({ source }) => ({ source })),
            true
          )
        );
    } catch {
      if (!request.signal.aborted) message.error(e("failed"));
    } finally {
      if (controller.current === request) setBusy(false);
    }
  };
  const toolbar = (
    <Flex align="center" justify="end" gap={8} wrap>
      <span>
        {filtered
          ? e("replies", { count, selected: chosen.length })
          : e("selectedCount", { count: chosen.length })}
      </span>
      <Button
        type="link"
        size="small"
        disabled={!total || busy}
        onClick={() => collect(false)}
      >
        {e("selectAll")}
      </Button>
      {!!chosen.length && (
        <Button
          type="link"
          size="small"
          disabled={busy}
          onClick={() => choose([])}
        >
          {e("clear")}
        </Button>
      )}
      <Button
        loading={busy}
        disabled={!total && !chosen.length}
        onClick={() =>
          modal.confirm({
            centered: true,
            title: e(chosen.length ? "exportSelected" : "exportAll", {
              count: chosen.length || total,
            }),
            onOk: () => collect(true),
          })
        }
      >
        {e("export")}
      </Button>
      <TraceActions
        sources={chosen.map((r) => r.source)}
        busy={busy}
        remember={() => remember(chosen)}
      />
    </Flex>
  );
  const segmentRow = (
    row: TrajectoryRecord,
    segment: TraceSegment,
    independent: boolean,
    open: (source: TraceSource) => void
  ) => {
    const entry = execution(row, segment);
    const label = e(independent ? "independentExecution" : "singleExecution", {
      number: segment.turn_no,
    });
    return (
      <Flex
        key={segment.trajectory_id}
        gap="small"
        align="center"
        wrap
        className="py-1"
      >
        {check(readable(segment) ? [entry] : [], label)}
        <button
          className="trajectory-link"
          disabled={!readable(segment)}
          onClick={() => open(entry.source)}
        >
          {label}
        </button>
        <span>#{segment.agent_id ?? "?"}</span>
        <AgentVersion version={segment.agent_version_no} />
        <Tag>{t("trajectory.availability." + segment.status)}</Tag>
        <code className="text-xs">{segment.trajectory_id}</code>
      </Flex>
    );
  };
  const renderRows = (
    row: TrajectoryRecord,
    open: (source: TraceSource) => void
  ) => (
    <div className="max-w-[1100px] px-3">
      {row.matched_replies?.map((r) => (
        <div key={sourceKey(r.source)}>
          <div className="flex items-center gap-4 border-b border-[var(--color-border)] py-3">
            {check(
              r.segments && !r.segments.every(readable) ? [] : [r],
              r.question_preview
            )}
            <button
              className="min-w-0 flex-1 cursor-pointer text-left"
              onClick={() => open(r.source)}
            >
              <div className="truncate font-medium text-[var(--color-brand)]">
                {r.question_preview}
              </div>
              <div className="truncate text-[var(--color-text-secondary)]">
                {r.answer_preview}
              </div>
            </button>
            {!r.segments?.length && (
              <AgentVersion version={r.agent_version_no} />
            )}
            <div className="w-52 truncate">
              <Tag
                color={
                  r.opinion_flag === "N"
                    ? "error"
                    : r.opinion_flag === "Y"
                      ? "success"
                      : undefined
                }
              >
                {e(r.opinion_flag || "noneFeedback")}
              </Tag>
              <Tooltip title={r.comment_preview}>{r.comment_preview}</Tooltip>
            </div>
            <div>
              {dayjs(r.started_at).format("YYYY-MM-DD HH:mm:ss")}
              <div className="text-xs text-[var(--color-text-secondary)]">
                #{r.source.assistant_message_id} ·{" "}
                {e("segment", { count: r.execution_count })}
              </div>
            </div>
          </div>
          <div className="ms-8">
            {r.segments?.map((segment) =>
              segmentRow(row, segment, false, open)
            )}
          </div>
        </div>
      ))}
      {row.independent_executions?.map((segment) =>
        segmentRow(row, segment, true, open)
      )}
    </div>
  );
  return {
    toolbar,
    filtered,
    renderRows,
    clear: () => {
      controller.current?.abort();
      choose([]);
    },
    column: {
      width: 44,
      key: "replies",
      title: check(page?.items.flatMap(selectable) ?? [], e("selectPage")),
      render: (_: unknown, row: TrajectoryRecord) =>
        check(selectable(row), e("selectConversation")),
    },
  };
}
export function TraceActions({
  sources,
  busy,
  remember,
}: {
  sources: TraceSource[];
  remember?: () => TrajectoryListState;
  busy?: boolean;
}) {
  const e = useEvolutionText();
  const access = useEvolutionAccess();
  const diagnosis = useOptionalDiagnosis();
  const router = useRouter();
  const replies = sources.filter(
    (s): s is Source => "assistant_message_id" in s
  );
  const mixed = replies.length !== sources.length;
  const canStart = access.observe && access.evaluation && access.center;
  const [review, setReview] = useState<"convert" | "offline">();
  const [seed, setSeed] = useState<StartValues>();
  const disabled = !sources.length || busy;
  return (
    <>
      <Button
        type="default"
        title={mixed ? e("replyRequired") : undefined}
        disabled={disabled || mixed}
        onClick={() => setReview("convert")}
      >
        {e("convert")}
      </Button>
      {canStart && !mixed && (
        <Button
          type="default"
          disabled={disabled}
          onClick={() => setReview("offline")}
        >
          {e("startOffline")}
        </Button>
      )}
      {diagnosis && access.observe && access.evaluation && (
        <Button
          type="primary"
          disabled={disabled || sources.length > 2000}
          title={sources.length > 2000 ? e("diagnosisLimit") : undefined}
          onClick={() => {
            diagnosis.select(sources, remember?.());
            router.push("/evaluation?tab=diagnosis");
          }}
        >
          {e("diagnosis.title")}
        </Button>
      )}
      {review && !mixed && (
        <TraceImport
          sources={replies}
          onConfigure={canStart && review === "offline" ? setSeed : undefined}
          onClose={() => setReview(undefined)}
        />
      )}
      {canStart && seed && (
        <StartTask seed={seed} onClose={() => setSeed(undefined)} />
      )}
    </>
  );
}
