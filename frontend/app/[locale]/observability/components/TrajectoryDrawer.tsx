// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useCallback, useEffect, useMemo, useState } from "react";
import { Alert, Spin, Button, Drawer } from "antd";
import { Clock3, Sparkles } from "lucide-react";
import { useTranslation } from "react-i18next";
import { MAX_TRAJECTORY_SEGMENTS } from "@/const/trajectory";
import {
  BodyCache,
  invalidatesTrajectory,
  formatMetric,
} from "@/lib/trajectory";
import { useConversationTrajectory } from "@/hooks/trajectory/useConversationTrajectory";
import type {
  ImportedTrajectory,
  TrajectoryExecution,
  TrajectoryRecord,
} from "@/types/trajectory";
import { TrajectoryExportButton } from "./TrajectoryExportButton";
import { TrajectoryError } from "./TrajectoryFeedback";
import { TrajectoryTimeline } from "./TrajectoryTimeline";
import { TrajectoryNodeDetail } from "./TrajectoryNodeDetail";
import { CopyTraceId, nodeDuration } from "./TrajectoryPresentation";

import type { Source } from "@/types/evolution";
import { sourceKey } from "@/lib/evolution";
export function TrajectoryDrawer({
  focusSource,
  row,
  imported,
  onClose,
  onReset,
}: {
  row: TrajectoryRecord;
  focusSource?: Source;
  imported?: ImportedTrajectory;
  onClose: () => void;
  onReset?: () => void;
}) {
  const { t } = useTranslation();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [invalidated, setInvalidated] = useState<unknown>(null);
  const [contentRevision, setContentRevision] = useState(0);
  const cache = useMemo(() => new BodyCache(), []);
  useEffect(() => () => cache.clear(), [cache]);
  const query = useConversationTrajectory(row, !imported);
  const pages = imported?.pages ?? query.data?.pages;
  const nodes = useMemo(
    () => [
      ...new Map(
        (pages ?? [])
          .flatMap(({ run, snapshot }) => {
            if (!run || !snapshot) return [];
            const key = (id: string) => `${run.trajectory_id}/${id}`;
            return [...snapshot.context_nodes, ...snapshot.nodes].map(
              (node) => ({
                ...node,
                id: key(node.id),
                parent_id: node.parent_id ? key(node.parent_id) : null,
                execution_root_id: snapshot.root_node_id
                  ? key(snapshot.root_node_id)
                  : undefined,
                trajectory_id: run.trajectory_id,
                round_no: run.round_no,
                matches_filters: run.matches_filters,
              })
            );
          })
          .map((node) => [node.id, node])
      ).values(),
    ],
    [pages]
  );
  const rootFor = (id?: string) =>
    pages?.find((p) => p.run?.trajectory_id === id)?.run?.source;
  const wanted =
    !selectedId &&
    focusSource &&
    nodes.find((n) => {
      const s = rootFor(n.trajectory_id);
      return (
        n.execution_root_id === n.id &&
        s &&
        sourceKey(s) === sourceKey(focusSource)
      );
    });
  const selected =
    nodes.find((node) => node.id === selectedId) ??
    (wanted || (!focusSource ? nodes[0] : undefined));
  const runsWithoutNodes = useMemo(() => {
    const withNodes = new Set(nodes.map((node) => node.trajectory_id));
    const emptyRuns = new Map<string, TrajectoryExecution>();
    for (const { run, snapshot } of pages ?? []) {
      if (
        run &&
        !withNodes.has(run.trajectory_id) &&
        (!snapshot || snapshot.scope.complete)
      ) {
        emptyRuns.set(run.trajectory_id, run);
      }
    }
    return [...emptyRuns.values()];
  }, [nodes, pages]);
  const fatal =
    invalidated ?? (invalidatesTrajectory(query.error) ? query.error : null);
  useEffect(() => {
    if (fatal != null) cache.clear();
  }, [fatal, cache]);
  const retry = () => {
    if (fatal && onReset) {
      onReset();
      return;
    }
    if (fatal) {
      cache.clear();
      setSelectedId(null);
      void query.refetch().then((result) => {
        if (result.isSuccess) setInvalidated(null);
      });
      return;
    }
    if (query.isFetchNextPageError && !fatal) void query.fetchNextPage();
    else if (query.isFetchPreviousPageError && !fatal)
      void query.fetchPreviousPage();
    else void query.refetch();
  };
  const canPage = !query.isFetching && !query.isError;
  const { fetchNextPage, fetchPreviousPage } = query;
  const loadNext = useCallback(
    () => void fetchNextPage({ cancelRefetch: false }),
    [fetchNextPage]
  );
  const loadPrevious = useCallback(
    () => void fetchPreviousPage({ cancelRefetch: false }),
    [fetchPreviousPage]
  );
  const canLoad = canPage && query.hasNextPage;
  useEffect(() => {
    if (focusSource && !selected && !selectedId && canLoad) loadNext();
  }, [focusSource, selected, selectedId, canLoad, loadNext]);
  const complete = !query.hasNextPage && !query.hasPreviousPage;
  const empty = !nodes.length && complete;
  const availability = pages?.[0]?.directory?.availability ?? row.availability;
  const emptyAvailability = pages?.some(
    ({ run }) => run?.availability === "partial"
  )
    ? "partial"
    : availability;
  return (
    <Drawer
      open
      title={t("trajectory.conversationDetail")}
      extra={!imported && <TrajectoryExportButton row={row} />}
      closable={{ placement: "end", "aria-label": t("trajectory.close") }}
      onClose={onClose}
      size="min(1800px, 98vw)"
      mask={{ closable: true }}
      classNames={{
        section: "!p-6 !shadow-[-2px_0_12px_0_rgba(0,0,0,0.08)]",
        header: "!m-0 !h-[28px] !shrink-0 !border-0 !p-0",
        title: "!text-[20px] !leading-[28px]",
        body: "!flex !min-h-0 !flex-1 !overflow-y-auto !px-0 !pt-4 !pb-0",
      }}
      footer={null}
    >
      <div className="trajectory-drawer-content">
        <div className="trajectory-viewer">
          <header className="trajectory-viewer-heading">
            <div className="trajectory-viewer-title">
              <h1>
                {row.root_agent_name || t("trajectory.unknownAgent")}
                {row.root_agent_deleted ? t("common.deletedAgentSuffix") : ""}
              </h1>
              <span className="trajectory-round-label">
                {formatMetric(row.round_count, 0)} {t("trajectory.roundUnit")}
              </span>
              <span
                className="trajectory-task-name"
                title={row.conversation_title || undefined}
              >
                {row.conversation_title}
              </span>
            </div>
            <div className="trajectory-viewer-identity">
              <span>Trace ID</span>
              <code>{row.conversation_id}</code>
              <CopyTraceId value={row.conversation_id} />
              <i />
              <span>
                <Clock3 size={12} />
                {nodeDuration(row.duration_ms)}
              </span>
              <span>
                <Sparkles size={12} />
                {formatMetric(row.usage?.total, 0)} Tokens
              </span>
            </div>
          </header>
          {!imported && query.isPending && (
            <div className="p-6 text-center">
              <Spin />
            </div>
          )}
          {(query.isError || fatal != null) && (
            <TrajectoryError error={fatal ?? query.error} retry={retry} />
          )}
          {fatal == null && pages && (
            <>
              {empty &&
                !runsWithoutNodes.length &&
                emptyAvailability !== "available" && (
                  <Alert
                    type="info"
                    showIcon
                    title={t(`trajectory.availability.${emptyAvailability}`)}
                  />
                )}
              <div className="trajectory-detail-grid">
                <TrajectoryTimeline
                  nodes={nodes}
                  unavailable={runsWithoutNodes}
                  bodyRevision={contentRevision}
                  selected={selected?.id}
                  complete={complete}
                  cache={cache}
                  onSelect={(node) => setSelectedId(node.id)}
                  fillViewport={
                    !query.hasPreviousPage &&
                    pages.length < MAX_TRAJECTORY_SEGMENTS
                  }
                  onEndReached={
                    canPage && query.hasNextPage ? loadNext : undefined
                  }
                  onStartReached={
                    canPage && query.hasPreviousPage ? loadPrevious : undefined
                  }
                />
                {!selected && focusSource && (
                  <span>
                    {t(
                      query.hasNextPage
                        ? "evolution.working"
                        : "evolution.replyMissing"
                    )}
                  </span>
                )}
                {selected && (
                  <TrajectoryNodeDetail
                    key={selected.id}
                    node={selected}
                    source={
                      !imported && selected.id === selected.execution_root_id
                        ? rootFor(selected.trajectory_id)
                        : undefined
                    }
                    conversationId={row.conversation_id}
                    cache={cache}
                    onLoaded={() => setContentRevision((value) => value + 1)}
                    onInvalidated={(error) => {
                      cache.clear();
                      setInvalidated(error);
                    }}
                    onParent={setSelectedId}
                  />
                )}
              </div>
              <footer className="trajectory-segment-navigation">
                <small>
                  {t("trajectory.loadedRange")} · {nodes.length}{" "}
                  {t("trajectory.nodes")}
                </small>
                {empty && availability === "unarchived" && onReset && (
                  <Button onClick={onReset}>
                    {t("trajectory.refreshData")}
                  </Button>
                )}
                {query.hasNextPage && (
                  <Button
                    disabled={query.isFetching}
                    loading={query.isFetchingNextPage}
                    onClick={loadNext}
                  >
                    {t("trajectory.loadMore")}
                  </Button>
                )}
              </footer>
            </>
          )}
        </div>
      </div>
    </Drawer>
  );
}
