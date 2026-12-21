// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useRef, useState, type ReactNode } from "react";
import {
  Checkbox,
  Pagination,
  Switch,
  Table,
  Tag,
  Tooltip,
  type TableColumnsType,
} from "antd";
import { useQuery } from "@tanstack/react-query";
import { formatMetric, formatTraceTime, recordKey } from "@/lib/trajectory";
import { trajectoryService } from "@/services/trajectoryService";
import type { TrajectoryRecord } from "@/types/trajectory";
import { TrajectoryStatus, userInputPreview } from "./TrajectoryPresentation";
import { useTranslation } from "react-i18next";
import { useEvolutionText } from "@/hooks/evolution/useEvolution";
import {
  chosenRound,
  ROUND_PAGE_SIZE,
  roundState,
  type TrajectoryRound,
} from "@/lib/trajectoryRounds";
import { sourceKey } from "@/lib/evolution";
import type { TraceSource } from "@/types/evolution";
import { AgentVersion } from "./AgentVersion";
import "./ConversationRounds.css";

interface SelectionProps {
  selected: ReadonlySet<string>;
  busy: boolean;
  toggle: (rounds: TrajectoryRound[], checked: boolean) => void;
}
interface Props extends SelectionProps {
  row: TrajectoryRecord;
  rounds: TrajectoryRound[];
  page: number;
  changePage: (page: number) => void;
  open: (source: TraceSource) => void;
}

export function RoundCheckbox({
  rounds,
  label,
  children,
  selected,
  busy,
  toggle,
}: SelectionProps & {
  rounds: TrajectoryRound[];
  label: string;
  children?: ReactNode;
}) {
  const state = roundState(rounds, selected);
  return (
    <Checkbox
      aria-label={label}
      checked={state.checked}
      indeterminate={state.indeterminate}
      disabled={!state.total || busy}
      onClick={(e) => e.stopPropagation()}
      onChange={(event) => toggle(rounds, event.target.checked)}
    >
      {children}
    </Checkbox>
  );
}

export function ConversationRounds({
  row,
  rounds,
  page,
  changePage,
  open,
  ...selection
}: Props) {
  const { t } = useTranslation();
  const e = useEvolutionText();
  const panel = useRef<HTMLElement>(null);
  const { count } = roundState(rounds, selection.selected);
  // Filtering an expanded conversation must not overwrite its normal page.
  const [selectedPage, setSelectedPage] = useState<number | null>(null);
  if (!count && selectedPage !== null) setSelectedPage(null);
  const onlySelected = selectedPage !== null && count > 0;
  const visible = onlySelected
    ? rounds.filter((item) => chosenRound(item, selection.selected))
    : rounds;
  const current = Math.max(
    1,
    Math.min(selectedPage ?? page, Math.ceil(visible.length / ROUND_PAGE_SIZE))
  );
  const start = (current - 1) * ROUND_PAGE_SIZE;
  const subset = visible.slice(start, start + ROUND_PAGE_SIZE);
  const paged = visible.length > ROUND_PAGE_SIZE;
  const missing = subset.flatMap(({ segment, reply, enabled }) =>
    enabled &&
    segment &&
    !reply?.question_preview?.trim() &&
    !segment.feedback?.question_preview?.trim()
      ? [segment.trajectory_id]
      : []
  );
  const inputs = useQuery({
    queryKey: ["trajectory-round-inputs", recordKey(row), missing],
    enabled: missing.length > 0,
    queryFn: ({ signal }) =>
      trajectoryService.roundInputs(row, missing, signal),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const previews = new Map(
    inputs.data?.items?.map((item) => [item.trajectory_id, item])
  );
  const renderedReplies = new Set<string>();
  const go = (value: number) => {
    if (onlySelected) setSelectedPage(value);
    else changePage(value);
    requestAnimationFrame(() => {
      const group = panel.current;
      const container = group?.closest(".trajectory-center");
      if (group && container) {
        const delta =
          group.getBoundingClientRect().top -
          container.getBoundingClientRect().top;
        if (delta < 0) container.scrollTop += delta;
      }
    });
  };
  const pageRows = subset.map((item) => {
    const { reply, segment, enabled } = item;
    const replyKey = reply && sourceKey(reply.source);
    const first = !!replyKey && !renderedReplies.has(replyKey);
    if (replyKey) renderedReplies.add(replyKey);
    const multi = (reply?.segments?.length ?? 0) > 1;
    const name = segment
      ? e(reply ? "singleExecution" : "independentExecution", {
          number: segment.turn_no,
        })
      : e("wholeReply");
    const preview = segment && previews.get(segment.trajectory_id);
    const question =
      reply?.question_preview?.trim() ||
      segment?.feedback?.question_preview?.trim() ||
      preview?.question_preview?.trim() ||
      userInputPreview(preview?.input_preview) ||
      (enabled && segment && inputs.isFetching
        ? e("questionLoading")
        : enabled && segment && inputs.isError
          ? e("questionLoadFailed")
          : e("questionMissing"));
    return {
      ...item,
      first,
      multi,
      name,
      question,
      feedback: reply ?? segment?.feedback,
    };
  });
  type Row = (typeof pageRows)[number];
  const columns: TableColumnsType<Row> = [
    {
      key: "selection",
      width: 44,
      className: "round-check",
      title: (
        <Tooltip title={e("checkRoundPage")}>
          <span className="page-check">
            <RoundCheckbox
              {...selection}
              rounds={subset}
              label={e("checkRoundPage")}
            >
              <span className="mobile-label">{e("checkRoundPage")}</span>
            </RoundCheckbox>
          </span>
        </Tooltip>
      ),
      render: (_, item) => (
        <RoundCheckbox
          {...selection}
          rounds={[item]}
          label={item.reply && !item.multi ? item.question : item.name}
        />
      ),
    },
    {
      key: "turn",
      title: e("roundColumn"),
      className: "round-cell",
      width: 76,
      render: (_, { enabled, source, segment }) =>
        segment ? (
          <button
            className="trajectory-link"
            disabled={!enabled}
            onClick={() => open(source)}
          >
            {t("trajectory.round", { number: segment.turn_no })}
          </button>
        ) : (
          "—"
        ),
    },
    {
      key: "question",
      title: e("questionAnswer"),
      className: "round-question",
      render: (
        _,
        { reply, feedback, first, question, name, multi, source, enabled }
      ) => {
        const group =
          multi && first ? rounds.filter((r) => r.reply === reply) : [];
        return (
          <div className="round-prompt">
            <button
              className="prompt-open"
              aria-label={first || !reply ? question : name}
              disabled={!reply && !enabled}
              onClick={() => open(reply?.source ?? source)}
            >
              <span title={question}>{question}</span>
              {feedback?.answer_preview && (
                <small title={feedback.answer_preview}>
                  {feedback.answer_preview}
                </small>
              )}
            </button>
            {multi && first && (
              <RoundCheckbox
                {...selection}
                busy={selection.busy || group.some((r) => !r.enabled)}
                label={question}
                rounds={group}
              >
                {e("wholeReply")}
              </RoundCheckbox>
            )}
          </div>
        );
      },
    },
    {
      key: "version",
      title: e("roundVersion"),
      className: "round-version",
      width: 68,
      render: (_, { segment, reply }) => {
        const version = segment
          ? segment.agent_version_no
          : reply?.agent_version_no;
        return (
          <span
            className={
              "trajectory-version-tag" + (version === 0 ? " is-draft" : "")
            }
          >
            <AgentVersion version={version} />
          </span>
        );
      },
    },
    {
      key: "status",
      title: t("trajectory.status"),
      className: "exec-result",
      width: 94,
      render: (_, { segment }) =>
        segment ? <TrajectoryStatus status={segment.status} /> : "—",
    },
    {
      key: "models",
      title: t("trajectory.models"),
      width: "10%",
      onCell: () => ({
        className: "round-models",
        "data-label": t("trajectory.models"),
      }),
      render: (_, { segment }) => {
        const models = segment?.models?.join(", ");
        return models ? (
          <Tooltip title={models}>
            <span className="trajectory-record-model">{models}</span>
          </Tooltip>
        ) : (
          "—"
        );
      },
    },
    {
      key: "duration",
      title: e("roundDuration"),
      width: 88,
      onCell: () => ({
        className: "round-duration",
        "data-label": e("roundDuration"),
      }),
      render: (_, { segment }) =>
        segment?.duration_ms == null
          ? "—"
          : formatMetric(segment.duration_ms / 1000) + " s",
    },
    {
      key: "tokens",
      title: t("trajectory.totalTokens"),
      width: 96,
      onCell: () => ({
        className: "round-tokens",
        "data-label": t("trajectory.totalTokens"),
      }),
      render: (_, { segment }) => formatMetric(segment?.total_tokens, 0),
    },
    {
      key: "opinion",
      title: e("opinion"),
      onCell: () => ({ "data-label": e("opinion"), className: "round-rating" }),
      width: 78,
      render: (_, { feedback }) => {
        if (!feedback) return "—";
        const flag = feedback.opinion_flag;
        return (
          <Tag
            color={
              flag === "Y" ? "success" : flag === "N" ? "error" : undefined
            }
          >
            {e(flag || "noneFeedback")}
          </Tag>
        );
      },
    },
    {
      key: "comment",
      title: e("comment"),
      onCell: () => ({
        "data-label": e("comment"),
        className: "round-comment",
      }),
      width: "8%",
      render: (_, { feedback }) => {
        const comment = feedback?.comment_preview?.trim();
        if (!comment) return feedback?.has_comment ? e("hasComment") : "—";
        return (
          <Tooltip title={comment}>
            <span className="comment-text">{comment}</span>
          </Tooltip>
        );
      },
    },
    {
      key: "time",
      title: e("executionTime"),
      className: "round-time",
      width: 160,
      render: (_, { segment, reply }) => {
        const date = segment?.started_at ?? reply?.started_at;
        return (
          <div className="exec-time">
            <span>{formatTraceTime(date)}</span>
            {reply && (
              <small>
                #{reply.source.assistant_message_id} ·{" "}
                {e("segment", { count: reply.execution_count })}
              </small>
            )}
          </div>
        );
      },
    },
    {
      key: "trajectory",
      title: e("trajectoryId"),
      className: "round-id",
      width: "clamp(116px, 25cqi - 212px, 302px)",
      render: (_, { segment, enabled, source }) => {
        const id = segment?.trajectory_id;
        return id ? (
          <Tooltip title={id}>
            <button
              className="exec-id"
              aria-label={id}
              disabled={!enabled}
              onClick={() => open(source)}
            >
              <code>
                <span className="id-compact">
                  {id.length > 12 ? id.slice(0, 6) + "…" + id.slice(-5) : id}
                </span>
                <span className="id-full">{id}</span>
              </code>
            </button>
          </Tooltip>
        ) : (
          "—"
        );
      },
    },
  ];
  return (
    <section
      ref={panel}
      className="trajectory-rounds"
      aria-label={e("executionRecords")}
    >
      <div className="round-nav">
        <div className="round-nav-left">
          <strong>{e("executionRecords")}</strong>
          <span className={count ? "picked" : undefined}>
            {count
              ? e("roundsSelected", { selected: count, total: rounds.length })
              : e("roundsTotal", { count: rounds.length })}
          </span>
          <label className="rounds-only">
            <Switch
              size="small"
              aria-label={e("onlyChosenRounds")}
              checked={onlySelected}
              disabled={!count || selection.busy}
              onChange={(on) => setSelectedPage(on ? 1 : null)}
            />
            {e("onlyChosenRounds")}
          </label>
        </div>
        {inputs.isError && (
          <button
            className="trajectory-link"
            onClick={() => void inputs.refetch()}
          >
            {e("retryQuestions")}
          </button>
        )}
        <div className="rating-controls">
          {paged && <small>{e("acrossPages")}</small>}
          {(["Y", "N"] as const).map((flag) => {
            const matching = visible.filter(
              ({ enabled, reply, segment }) =>
                enabled && (reply ?? segment?.feedback)?.opinion_flag === flag
            );
            const name = e(flag === "Y" ? "allPositive" : "allNegative");
            return (
              <Tooltip key={flag} title={e("ratingScope")}>
                <span>
                  <RoundCheckbox {...selection} label={name} rounds={matching}>
                    {name} ({matching.length})
                  </RoundCheckbox>
                </span>
              </Tooltip>
            );
          })}
        </div>
      </div>
      <Table<Row>
        className="execution-table"
        size="middle"
        tableLayout="fixed"
        columns={columns}
        rowKey={(item) => sourceKey(item.source)}
        dataSource={pageRows}
        pagination={false}
        onRow={(item) => {
          const checked = chosenRound(item, selection.selected);
          const canCheck = item.enabled && !selection.busy;
          return {
            className:
              "round-entry" +
              (checked ? " is-checked" : "") +
              (canCheck ? " can-check" : ""),
            onClick: (event) => {
              if (
                canCheck &&
                !(event.target as Element).closest("button,label,input")
              )
                selection.toggle([item], !checked);
            },
          };
        }}
      />
      {paged && (
        <nav className="round-pages" aria-label={e("roundPages")}>
          <span aria-live="polite">
            {e("roundRange", {
              start: start + 1,
              end: start + subset.length,
              total: visible.length,
            })}
          </span>
          <Pagination
            size="small"
            current={current}
            pageSize={ROUND_PAGE_SIZE}
            total={visible.length}
            showSizeChanger={false}
            showLessItems
            showQuickJumper
            onChange={go}
          />
        </nav>
      )}
    </section>
  );
}
