// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { sourceKey } from "@/lib/evolution";
import type {
  MatchedReply,
  TraceSegment,
  Source,
  TraceSource,
  TraceSelection,
} from "@/types/evolution";
import type {
  TrajectoryRecord,
  TrajectoryListState,
  StepSearchHit,
} from "@/types/trajectory";

export const ROUND_PAGE_SIZE = 10;
type Chosen = TrajectoryListState["chosen"];
export interface TrajectoryRound {
  source: TraceSource;
  title?: string;
  segment?: TraceSegment;
  reply?: MatchedReply;
  enabled: boolean;
}

export function execution(row: TrajectoryRecord, segment: TraceSegment) {
  return {
    ...segment,
    source: {
      conversation_id: Number(row.conversation_id),
      trajectory_id: segment.trajectory_id,
    },
  };
}

export function readable(segment: Pick<TraceSegment, "status">) {
  return ["success", "error", "cancelled", "partial"].includes(segment.status);
}

export function reviewKey(source: Source) {
  return `${sourceKey(source)}:${source.feedback_revision}`;
}

type SearchSelection = Pick<
  StepSearchHit,
  | "conversation_id"
  | "trajectory_id"
  | "status"
  | "reply_source"
  | "reply_execution_count"
>;

// A reply may include other runs that never matched the tool or this page.
export function searchSources(selected: SearchSelection[]): TraceSource[] {
  const runs = new Map(selected.map((run) => [run.trajectory_id, run]));
  const groups = new Map<string, SearchSelection[]>();
  for (const run of runs.values()) {
    if (!readable(run)) continue;
    const key = run.reply_source
      ? reviewKey(run.reply_source)
      : run.trajectory_id;
    const group = groups.get(key) ?? [];
    group.push(run);
    groups.set(key, group);
  }
  return [...groups.values()].flatMap((group): TraceSource[] => {
    const source = group[0].reply_source;
    if (
      source &&
      group.every(
        (run) =>
          run.reply_execution_count === group.length &&
          run.conversation_id === source.conversation_id
      )
    )
      return [source];
    return group.map(({ conversation_id, trajectory_id }) => ({
      conversation_id,
      trajectory_id,
    }));
  });
}

export function selectable(row: TrajectoryRecord): TraceSelection[] {
  return [
    ...(row.matched_replies ?? []).filter(
      (reply) => !reply.segments || reply.segments.every(readable)
    ),
    ...(row.independent_executions ?? [])
      .filter(readable)
      .map((segment) => execution(row, segment)),
  ];
}

export function conversationRounds(row: TrajectoryRecord): TrajectoryRound[] {
  const rounds: TrajectoryRound[] = [];
  const title = row.conversation_title || row.root_agent_name || undefined;
  const add = (segment: TraceSegment, reply?: MatchedReply) => {
    rounds.push({
      source: execution(row, segment).source,
      title,
      segment,
      reply,
      enabled: readable(segment),
    });
  };
  for (const reply of row.matched_replies ?? []) {
    if (reply.segments?.length)
      reply.segments.forEach((segment) => add(segment, reply));
    else rounds.push({ reply, source: reply.source, title, enabled: true });
  }
  for (const segment of row.independent_executions ?? []) add(segment);
  // Older summaries have no turn number. Preserve their relative order without inventing one.
  return rounds.sort(
    (a, b) =>
      (a.segment?.turn_no ?? Infinity) - (b.segment?.turn_no ?? Infinity)
  );
}

export function chosenRound(
  round: TrajectoryRound,
  selected: ReadonlySet<string>
) {
  return (
    round.enabled &&
    (selected.has(sourceKey(round.source)) ||
      (!!round.reply && selected.has(sourceKey(round.reply.source))))
  );
}

function segmentRef(reply: MatchedReply, segment: TraceSegment) {
  return {
    conversation_id: reply.source.conversation_id,
    trajectory_id: segment.trajectory_id,
  };
}

// Store just one reply reference for a complete answer. Split it back into
// execution references when the user removes a single turn, even across pages.
export function changeRounds(
  previous: Chosen,
  rounds: TrajectoryRound[],
  checked: boolean
): Chosen {
  const next = new Map(previous.map((item) => [sourceKey(item.source), item]));
  const touched = new Map<string, { reply: MatchedReply; title?: string }>();
  for (const { source, reply, segment, title, enabled } of rounds) {
    if (!enabled) continue;
    if (reply?.segments?.length) {
      const parent = sourceKey(reply.source);
      if (!touched.has(parent) && next.delete(parent)) {
        for (const segment of reply.segments) {
          const ref = segmentRef(reply, segment);
          if (readable(segment))
            next.set(sourceKey(ref), {
              source: ref,
              title,
              startedAt: segment.started_at,
            });
        }
      }
      touched.set(parent, { reply, title });
    }
    const key = sourceKey(source);
    if (checked)
      next.set(key, {
        source,
        title,
        startedAt: segment ? segment.started_at : reply?.started_at,
      });
    else next.delete(key);
  }
  for (const [key, { reply, title }] of touched) {
    const children = reply.segments!.map((s) =>
      sourceKey(segmentRef(reply, s))
    );
    if (children.every((child) => next.has(child))) {
      for (const child of children) next.delete(child);
      next.set(key, {
        source: reply.source,
        title,
        startedAt: reply.started_at,
      });
    }
  }
  return Array.from(next.values());
}

export function roundState(
  rounds: TrajectoryRound[],
  selected: ReadonlySet<string>
) {
  const available = rounds.filter((round) => round.enabled);
  const count = available.filter((round) =>
    chosenRound(round, selected)
  ).length;
  return {
    count,
    total: available.length,
    checked: count > 0 && count === available.length,
    indeterminate: count > 0 && count < available.length,
  };
}
