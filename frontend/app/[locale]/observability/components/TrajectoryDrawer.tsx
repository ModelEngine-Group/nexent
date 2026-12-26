// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { readPreparedTrajectory } from "@/services/trajectoryPreparation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Alert, Spin, Button, Drawer, Progress } from "antd";
import { ChevronDown, Clock3, Sparkles } from "lucide-react";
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
  StepSearchOrigin,
  TrajectoryExecution,
  TrajectoryRecord,
} from "@/types/trajectory";
import { TrajectoryExportButton } from "./TrajectoryExportButton";
import { TrajectoryError } from "./TrajectoryFeedback";
import { TrajectoryTimeline } from "./TrajectoryTimeline";
import { TrajectoryNodeDetail } from "./TrajectoryNodeDetail";
import { CopyTraceId, nodeDuration } from "./TrajectoryPresentation";

import type { Source, ExecutionSource, StepReference } from "@/types/evolution";
import { useInfiniteQuery } from "@tanstack/react-query";
import { useEvolutionAccess } from "@/hooks/evolution/useEvolution";
import { trajectoryService } from "@/services/trajectoryService";
import { ApiError } from "@/services/api";
import { sourceKey } from "@/lib/evolution";
export function TrajectoryDrawer({
  focusSource,
  row,
  imported,
  onSearch,
  onClose,
  onReset,
}: {
  row: TrajectoryRecord;
  focusSource?: Source;
  imported?: ImportedTrajectory;
  onSearch?: (origin: StepSearchOrigin) => void;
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
  const refresh = empty && availability === "unarchived" && onReset;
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
          {!imported && query.progress !== null && (
            <div
              role="status"
              className="flex shrink-0 items-center gap-3 px-6 py-2 text-sm"
            >
              <span>{t("trajectory.preparingSnapshot")}</span>
              <Progress
                aria-label={t("trajectory.preparingSnapshot")}
                className="min-w-0 max-w-xs flex-1"
                size="small"
                status="active"
                percent={query.progress}
              />
            </div>
          )}
          {!imported && query.isPending && query.progress === null && (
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
                <div className="trajectory-timeline-panel">
                  <TrajectoryTimeline
                    nodes={nodes}
                    imported={!!imported}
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
                      canPage && query.hasPreviousPage
                        ? loadPrevious
                        : undefined
                    }
                  />
                  {(query.hasNextPage || refresh) && (
                    <footer className="trajectory-segment-navigation">
                      {refresh && (
                        <Button onClick={refresh}>
                          {t("trajectory.refreshData")}
                        </Button>
                      )}
                      {query.hasNextPage && (
                        <Button
                          color="primary"
                          variant="filled"
                          icon={<ChevronDown size={16} aria-hidden />}
                          disabled={query.isFetching}
                          loading={query.isFetchingNextPage}
                          onClick={loadNext}
                        >
                          {t("trajectory.loadMore")}
                        </Button>
                      )}
                    </footer>
                  )}
                </div>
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
                    imported={!!imported}
                    onSearch={imported ? undefined : onSearch}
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
            </>
          )}
        </div>
      </div>
    </Drawer>
  );
}

/** Resolve report references without scanning or guessing from the loaded conversation page. */
export function ExecutionDrawer({
  reference,
  row,
  onSearch,
  returnLabel,
  onClose,
}: {
  reference: ExecutionSource & StepReference;
  onSearch?: (origin: StepSearchOrigin) => void;
  returnLabel?: string;
  row?: TrajectoryRecord;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { scope } = useEvolutionAccess();
  const [selectedId, select] = useState<string>();
  const [invalid, setInvalid] = useState<unknown>();
  const [revision, setRevision] = useState(0);
  const cache = useMemo(() => new BodyCache(), []);
  useEffect(() => () => cache.clear(), [cache]);
  const { conversation_id, trajectory_id, node_id, trace_id, span_id } =
    reference;
  const conversationId = String(conversation_id);
  const query = useInfiniteQuery({
    queryKey: [
      "trajectory-evidence",
      ...scope,
      row?.tenant_id,
      row?.user_id,
      reference,
    ],
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam, signal }) => {
      const page = await readPreparedTrajectory(
        (resume_cursor) =>
          trajectoryService.snapshot(
            {
              conversation_id: conversationId,
              trajectory_id,
              tenant_id: row?.tenant_id,
              user_id: row?.user_id,
            },
            { ...(pageParam ? { cursor: pageParam } : { node_id }), resume_cursor },
            signal
          ),
        signal
      );
      const node = page.nodes.find((n) => n.id === node_id);
      if (
        page.trajectory_id !== trajectory_id ||
        String(page.conversation_id) !== conversationId ||
        (!pageParam &&
          node_id &&
          (!node ||
            !trace_id ||
            !span_id ||
            node.source.trace_id !== trace_id ||
            node.source.span_id !== span_id))
      ) {
        throw new ApiError("step_mismatch", "Original step unavailable");
      }
      return page;
    },
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
  const pages = query.data?.pages;
  const nodes = useMemo(
    () => [
      ...new Map(
        (pages ?? []).flatMap((p) =>
          [...p.context_nodes, ...p.nodes].map(
            (n) =>
              [
                n.id,
                {
                  ...n,
                  trajectory_id,
                  execution_root_id: p.root_node_id ?? undefined,
                },
              ] as const
          )
        )
      ).values(),
    ],
    [pages, trajectory_id]
  );
  const target =
    selectedId ?? node_id ?? pages?.[0].root_node_id ?? nodes[0]?.id;
  const selected = nodes.find((n) => n.id === target);
  const error = invalid ?? query.error;
  return (
    <Drawer
      open
      title={t("evolution.originalExecution")}
      size="min(1800px, 98vw)"
      onClose={onClose}
      extra={
        <Button onClick={onClose}>
          {returnLabel ??
            t(row ? "trajectory.close" : "evolution.returnReport")}
        </Button>
      }
    >
      <div className="trajectory-drawer-content">
        <div className="flex flex-wrap items-center gap-2">
          <code>
            #{conversationId} · {trajectory_id}
          </code>
          {selected && (
            <>
              <code>{selected.id}</code>
              <code>Span ID · {selected.source.span_id}</code>
            </>
          )}
        </div>
        {query.isPending && <Spin />}
        {error != null ? (
          <TrajectoryError
            error={error}
            retry={() => {
              cache.clear();
              setInvalid(undefined);
              void query.refetch();
            }}
          />
        ) : (
          selected && (
            <div className="trajectory-viewer">
              <div className="trajectory-detail-grid">
                <TrajectoryTimeline
                  nodes={nodes}
                  selected={target}
                  initialFocus={node_id}
                  cache={cache}
                  bodyRevision={revision}
                  complete={!query.hasNextPage}
                  onSelect={(n) => select(n.id)}
                />
                <TrajectoryNodeDetail
                  key={selected.id}
                  node={selected}
                  conversationId={conversationId}
                  cache={cache}
                  onSearch={onSearch}
                  onParent={select}
                  onLoaded={() => setRevision((r) => r + 1)}
                  onInvalidated={(e) => {
                    cache.clear();
                    setInvalid(e);
                  }}
                />
              </div>
              {query.hasNextPage && (
                <Button
                  loading={query.isFetching}
                  onClick={() => query.fetchNextPage()}
                >
                  {t("trajectory.loadMore")}
                </Button>
              )}
            </div>
          )
        )}
        {!error && pages && !selected && (
          <Alert type="warning" title={t("evolution.replyMissing")} />
        )}
      </div>
    </Drawer>
  );
}
