// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState, useRef, useEffect } from "react";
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
import type { MatchedReply, Source, StartValues } from "@/types/evolution";
import type {
  RecordsPage,
  RecordsRequest,
  TrajectoryFilters,
  TrajectoryRecord,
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
  const start = value.reply_started_from
    ? dayjs(value.reply_started_from)
    : null;
  const end = value.reply_started_to ? dayjs(value.reply_started_to) : null;
  const setTime = (from: Dayjs | null, to: Dayjs | null) => {
    if (from && to && from.isAfter(to)) {
      message.warning(e("invalidReplyRange"));
      return;
    }
    change({
      ...value,
      reply_started_from: from?.toISOString(),
      reply_started_to: to?.toISOString(),
    });
  };
  return (
    <>
      <label>
        <span>{e("executionVersion")}</span>
        <Select
          allowClear
          aria-label={e("executionVersion")}
          disabled={!value.agent_id}
          placeholder={value.agent_id ? e("allVersions") : e("pickAgent")}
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
        <span>{e("opinion")}</span>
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
        <span>{e("comment")}</span>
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
      <label>
        <span>{e("replyFrom")}</span>
        <DatePicker
          aria-label={e("replyFrom")}
          showTime
          value={start}
          maxDate={end ?? undefined}
          onChange={(date) => setTime(date, end)}
        />
      </label>
      <label>
        <span>{e("replyTo")}</span>
        <DatePicker
          aria-label={e("replyTo")}
          showTime
          value={end}
          minDate={start ?? undefined}
          onChange={(date) => setTime(start, date)}
        />
      </label>
    </>
  );
}
export function useReplySelection(params: RecordsRequest, page?: RecordsPage) {
  const [chosen, choose] = useState<MatchedReply[]>([]);
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  const e = useEvolutionText();
  const { modal, message } = App.useApp();
  const count = page?.matched_reply_count ?? 0;
  const selected = new Set(chosen.map((r) => sourceKey(r.source)));
  const toggle = (rows: MatchedReply[], checked: boolean) =>
    choose((prev) => mergeSelection(prev, rows, checked));
  const check = (rows: MatchedReply[], label: string) => {
    const checked = rows.filter((row) =>
      selected.has(sourceKey(row.source))
    ).length;
    return (
      <Checkbox
        aria-label={label}
        onClick={(e) => e.stopPropagation()}
        disabled={!rows.length}
        checked={!!checked && checked === rows.length}
        indeterminate={checked > 0 && checked < rows.length}
        onChange={(ev) => toggle(rows, ev.target.checked)}
      />
    );
  };
  const collect = async (exportFile: boolean) => {
    if (exportFile && chosen.length) {
      downloadJson("trace-replies", chosen);
      return;
    }
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    setBusy(true);
    try {
      let rows: MatchedReply[] = [];
      let offset = 0;
      for (let i = 1; i === 1 || offset < (page?.total || 0); i++) {
        const result = await trajectoryService.records(
          { ...params, page: i, page_size: 20 },
          request.signal
        );
        if (!result.items.length) break;
        offset += result.items.length;
        rows = mergeSelection(
          rows,
          result.items.flatMap((r) => r.matched_replies ?? []),
          true
        );
      }
      if (request.signal.aborted) return;
      if (exportFile) downloadJson("trace-replies", rows);
      else choose(rows);
    } catch {
      if (!request.signal.aborted) message.error(e("failed"));
    } finally {
      if (controller.current === request) setBusy(false);
    }
  };
  const toolbar = (
    <Flex align="center" justify="end" gap={8} wrap>
      <span>{e("replies", { count, selected: chosen.length })}</span>
      <Button
        type="link"
        size="small"
        disabled={!count || busy}
        onClick={() => collect(false)}
      >
        {e("selectAll")}
      </Button>
      {!!chosen.length && (
        <Button type="link" size="small" onClick={() => choose([])}>
          {e("clear")}
        </Button>
      )}
      <Button
        loading={busy}
        disabled={!count && !chosen.length}
        onClick={() =>
          modal.confirm({
            centered: true,
            title: e(chosen.length ? "exportSelected" : "exportAll", {
              count: chosen.length || count,
            }),
            onOk: () => collect(true),
          })
        }
      >
        {e("export")}
      </Button>
      <TraceActions sources={chosen.map((r) => r.source)} busy={busy} />
    </Flex>
  );
  const renderRows = (
    row: TrajectoryRecord,
    open: (source: Source) => void
  ) => (
    <div className="max-w-[1100px] px-3">
      {row.matched_replies?.map((r) => (
        <div
          key={sourceKey(r.source)}
          className="flex items-center gap-4 border-b border-[var(--color-border)] py-3"
        >
          {check([r], r.question_preview)}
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
          <AgentVersion version={r.agent_version_no} />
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
      ))}
    </div>
  );
  return {
    toolbar,
    renderRows,
    clear: () => {
      controller.current?.abort();
      choose([]);
    },
    column: {
      width: 44,
      key: "replies",
      title: check(
        page?.items.flatMap((r) => r.matched_replies ?? []) ?? [],
        e("selectPage")
      ),
      render: (_: unknown, row: TrajectoryRecord) =>
        check(row.matched_replies ?? [], e("selectConversation")),
    },
  };
}
export function TraceActions({
  sources,
  busy,
}: {
  sources: Source[];
  busy?: boolean;
}) {
  const e = useEvolutionText();
  const access = useEvolutionAccess();
  const canStart = access.observe && access.evaluation && access.center;
  const [review, setReview] = useState<"convert" | "offline">();
  const [seed, setSeed] = useState<StartValues>();
  const disabled = !sources.length || busy;
  return (
    <>
      <Button
        type={canStart ? "default" : "primary"}
        disabled={disabled}
        onClick={() => setReview("convert")}
      >
        {e("convert")}
      </Button>
      {canStart && (
        <Button
          type="primary"
          disabled={disabled}
          onClick={() => setReview("offline")}
        >
          {e("startOffline")}
        </Button>
      )}
      {review && (
        <TraceImport
          sources={sources}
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
