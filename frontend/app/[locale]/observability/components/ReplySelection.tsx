// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState, useRef, useEffect, useId } from "react";
import { useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import { useOptionalDiagnosis } from "@/hooks/evolution/diagnosis";
import { Button, Drawer, DatePicker, Select, Flex, App } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import {
  useEvolutionText,
  useEvolutionAccess,
} from "@/hooks/evolution/useEvolution";
import { trajectoryService } from "@/services/trajectoryService";
import { sourceKey } from "@/lib/evolution";
import type {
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
import { ConversationRounds, RoundCheckbox } from "./ConversationRounds";
import {
  changeRounds,
  conversationRounds,
  execution,
  readable,
  selectable,
  type TrajectoryRound,
} from "@/lib/trajectoryRounds";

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

export function useReplySelection(
  params: RecordsRequest,
  page: RecordsPage | undefined,
  saved: TrajectoryListState | undefined,
  remember: (chosen: TrajectoryListState["chosen"]) => TrajectoryListState
) {
  const [chosen, choose] = useState<TrajectoryListState["chosen"]>(
    saved?.chosen ?? []
  );
  const [preview, setPreview] = useState<TraceSelection[]>();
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
  const toggle = (rounds: TrajectoryRound[], checked: boolean) =>
    choose((prev) => changeRounds(prev, rounds, checked));
  const selection = { toggle, selected, busy };
  const check = (rounds: TrajectoryRound[], label: string) => (
    <RoundCheckbox {...selection} rounds={rounds} label={label} />
  );
  const collect = async (action: "export" | "select" | "preview") => {
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    setBusy(true);
    try {
      // Keep only references across navigation. Re-read authorized summaries for export.
      const summaries = new Map<string, TraceSelection>();
      const allRounds: TrajectoryRound[] = [];
      const selectedOnly = action !== "select" && selected.size > 0;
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
          if (action === "select") {
            allRounds.push(...conversationRounds(item));
            continue;
          }
          const candidates = selectable(item);
          if (selectedOnly) {
            for (const reply of item.matched_replies ?? []) {
              for (const segment of reply.segments ?? []) {
                if (readable(segment))
                  candidates.push(execution(item, segment));
              }
            }
          }
          for (const entry of candidates) {
            const key = sourceKey(entry.source);
            if (!selectedOnly || selected.has(key)) summaries.set(key, entry);
          }
        }
        if (selectedOnly && summaries.size === selected.size) break;
      }
      if (request.signal.aborted) return;
      if (action === "select") {
        toggle(allRounds, true);
        return;
      }
      const rows = [...summaries.values()];
      if (selectedOnly && rows.length !== selected.size)
        throw new Error("snapshot_reset");
      if (action === "preview") setPreview(rows);
      else downloadJson("trace-replies", rows);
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
          ? total > count
            ? e("matchedSources", { count: total, selected: chosen.length })
            : e("replies", { count, selected: chosen.length })
          : e("selectedCount", { count: chosen.length })}
      </span>
      <Button
        type="link"
        size="small"
        disabled={!total || busy}
        onClick={() => collect("select")}
      >
        {e("selectAll")}
      </Button>
      {!!chosen.length && (
        <Button size="small" disabled={busy} onClick={() => collect("preview")}>
          {e("viewSelection")}
        </Button>
      )}
      <Drawer
        title={e("viewSelection")}
        open={!!preview}
        onClose={() => setPreview(undefined)}
        size="min(560px, 100vw)"
      >
        {preview?.map((entry) => (
          <div
            className="trajectory-selection-preview"
            key={sourceKey(entry.source)}
          >
            <div>
              <small>
                {e("previewConversation", { id: entry.source.conversation_id })}
              </small>
              {"question_preview" in entry ? (
                <>
                  <p>{entry.question_preview}</p>
                  <small>{entry.answer_preview}</small>
                </>
              ) : (
                <p>
                  {e("singleExecution", { number: entry.turn_no })} ·{" "}
                  <code>{entry.trajectory_id}</code>
                </p>
              )}
            </div>
            <Button
              size="small"
              onClick={() => {
                const key = sourceKey(entry.source);
                choose((prev) =>
                  prev.filter((row) => sourceKey(row.source) !== key)
                );
                const rest = preview.filter(
                  (row) => sourceKey(row.source) !== key
                );
                setPreview(rest.length ? rest : undefined);
              }}
            >
              {e("removeSelection")}
            </Button>
          </div>
        ))}
      </Drawer>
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
            onOk: () => collect("export"),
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
  const renderRows = (
    row: TrajectoryRecord,
    open: (source: TraceSource) => void,
    roundPage: number,
    changePage: (page: number) => void
  ) => (
    <ConversationRounds
      {...selection}
      row={row}
      rounds={conversationRounds(row)}
      page={roundPage}
      changePage={changePage}
      open={open}
    />
  );
  return {
    toolbar,
    filtered,
    renderRows,
    clear: () => {
      controller.current?.abort();
      setPreview(undefined);
      choose([]);
    },
    column: {
      width: 44,
      key: "replies",
      title: check(
        page?.items.flatMap(conversationRounds) ?? [],
        e("selectPage")
      ),
      render: (_: unknown, row: TrajectoryRecord) =>
        check(conversationRounds(row), e("selectConversation")),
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
