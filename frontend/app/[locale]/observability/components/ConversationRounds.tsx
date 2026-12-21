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
import dayjs from "dayjs";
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
  const standalone = rounds.every((item) => !item.reply);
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
    const { reply, segment } = item;
    const replyKey = reply && sourceKey(reply.source);
    const first = !!replyKey && !renderedReplies.has(replyKey);
    if (replyKey) renderedReplies.add(replyKey);
    const multi = (reply?.segments?.length ?? 0) > 1;
    const name = segment
      ? e(reply ? "singleExecution" : "independentExecution", {
          number: segment.turn_no,
        })
      : e("wholeReply");
    const question = reply?.question_preview || name;
    return { ...item, first, multi, name, question };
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
      width: 92,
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
      render: (_, { reply, first, question, name, multi, source, enabled }) => {
        const group =
          multi && first ? rounds.filter((r) => r.reply === reply) : [];
        return (
          <div className="round-prompt">
            <button
              className="prompt-open"
              aria-label={first ? question : name}
              disabled={!reply && !enabled}
              onClick={() => open(reply?.source ?? source)}
            >
              <span title={question}>{question}</span>
              {reply && (
                <small title={reply.answer_preview}>
                  {reply.answer_preview}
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
      key: "agent",
      title: e("agentVersion"),
      className: "round-agent",
      width: 125,
      render: (_, { segment, reply }) => (
        <div className="exec-agent">
          <span>#{segment?.agent_id ?? reply?.root_agent_id ?? "?"}</span>
          <AgentVersion
            version={
              segment ? segment.agent_version_no : reply?.agent_version_no
            }
          />
        </div>
      ),
    },
    {
      key: "status",
      title: e("replyStatus"),
      className: "exec-result",
      width: 120,
      render: (_, { segment }) =>
        segment ? (
          <Tag>{t("trajectory.availability." + segment.status)}</Tag>
        ) : (
          "—"
        ),
    },
    {
      key: "opinion",
      title: e("opinion"),
      onCell: () => ({ "data-label": e("opinion"), className: "round-rating" }),
      width: 94,
      render: (_, { reply }) => {
        if (!reply) return "—";
        const flag = reply.opinion_flag;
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
      width: "15%",
      render: (_, { reply }) => {
        const comment = reply?.comment_preview?.trim();
        if (!comment) return reply?.has_comment ? e("hasComment") : "—";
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
      width: 178,
      render: (_, { segment, reply }) => {
        const date = segment?.started_at ?? reply?.started_at;
        return (
          <div className="exec-time">
            <span>
              {date ? dayjs(date).format("YYYY-MM-DD HH:mm:ss") : "—"}
            </span>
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
      width: standalone ? "24%" : "15%",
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
                  {id.length > 16 ? id.slice(0, 8) + "…" + id.slice(-6) : id}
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
      className={"trajectory-rounds" + (standalone ? " only-independent" : "")}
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
        <div className="rating-controls">
          {paged && <small>{e("acrossPages")}</small>}
          {(["Y", "N"] as const).map((flag) => {
            const matching = visible.filter(
              (item) => item.enabled && item.reply?.opinion_flag === flag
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
