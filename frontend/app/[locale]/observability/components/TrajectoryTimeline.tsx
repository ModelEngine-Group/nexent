// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Empty, Select, Button, Input } from "antd";
import {
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  ChevronsUpDown,
  CircleX,
  Search,
  TriangleAlert,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { useToolDisplayNames } from "@/hooks/agent/useToolDisplayNames";
import {
  BodyCache,
  filterTree,
  formatMetric,
  formatTraceTime,
} from "@/lib/trajectory";
import type { TrajectoryExecution, TrajectoryNode } from "@/types/trajectory";
import { AgentVersion } from "./AgentVersion";
import {
  NodeIcon,
  TrajectoryStatus,
  agentCoreLabel,
  nodeDuration,
  trajectoryNodeName,
  userInputPreview,
} from "./TrajectoryPresentation";

const noExecutions: TrajectoryExecution[] = [];
const ROW_HEIGHT = 44;
type TimelineRow =
  | { node: TrajectoryNode; depth: number }
  | { execution: TrajectoryExecution; depth: number }
  | { heading: TrajectoryNode; depth: number }
  | { axis: TrajectoryNode; depth: number };

function rowKey(row: TimelineRow) {
  if ("node" in row) return row.node.id;
  if ("heading" in row) return `heading:${row.heading.id}`;
  if ("axis" in row) return `axis:${row.axis.id}`;
  return `execution:${row.execution.trajectory_id}`;
}

export function TrajectoryTimeline({
  nodes: sourceNodes,
  root,
  selected,
  initialFocus,
  complete,
  cache,
  bodyRevision = 0,
  onSelect,
  fillViewport = false,
  onStartReached,
  onEndReached,
  imported = false,
  unavailable = noExecutions,
}: {
  nodes: TrajectoryNode[];
  root?: TrajectoryNode;
  selected?: string;
  initialFocus?: string;
  complete: boolean;
  cache: BodyCache;
  bodyRevision?: number;
  onSelect: (node: TrajectoryNode) => void;
  fillViewport?: boolean;
  onStartReached?: () => void;
  onEndReached?: () => void;
  imported?: boolean;
  unavailable?: TrajectoryExecution[];
}) {
  const { t } = useTranslation();
  const resolveToolName = useToolDisplayNames(!imported);
  const sourceById = useMemo(
    () => new Map(sourceNodes.map((node) => [node.id, node])),
    [sourceNodes]
  );
  const nodes = useMemo(() => {
    let changed = false;
    const localized = sourceNodes.map((node) => {
      const name = trajectoryNodeName(node, t, resolveToolName);
      if (name === node.name) return node;
      changed = true;
      return { ...node, name };
    });
    return changed ? localized : sourceNodes;
  }, [sourceNodes, t, resolveToolName]);
  const container = useRef<HTMLDivElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const lastTop = useRef(0);
  const touchStart = useRef<{ y: number; top: number } | null>(null);
  const scrollAnchor = useRef<{
    rows: TimelineRow[];
    panelTop: number;
  } | null>(null);
  const [viewport, setViewport] = useState({ top: 0, height: 800 });
  const [search, setSearch] = useState("");
  const [kind, setKind] = useState("");
  const [collapsed, setCollapsed] = useState(new Set<string>());
  const filtering = !!search.trim() || !!kind;
  useEffect(() => {
    if (
      !fillViewport ||
      filtering ||
      !onEndReached ||
      !end.current ||
      typeof IntersectionObserver === "undefined"
    )
      return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) onEndReached();
      },
      { root: container.current, rootMargin: "80px" }
    );
    observer.observe(end.current);
    return () => observer.disconnect();
  }, [fillViewport, filtering, onEndReached]);
  const searchRevision = search.trim() ? bodyRevision : 0;
  const { rows, byId, children } = useMemo(() => {
    const visible = filterTree(nodes, search, kind, undefined, (id, query) =>
      cache.matches(`${id}:`, query)
    );
    const byId = new Map(nodes.map((node) => [node.id, node]));
    const children = new Map<string, TrajectoryNode[]>();
    for (const node of nodes) {
      const key =
        node.parent_id && byId.has(node.parent_id) ? node.parent_id : "";
      const siblings = children.get(key) ?? [];
      siblings.push(node);
      children.set(key, siblings);
    }
    const treeRows: { node: TrajectoryNode; depth: number }[] = [];
    const visited = new Set<string>();
    function walk(node: TrajectoryNode, depth: number) {
      if (visited.has(node.id)) return;
      visited.add(node.id);
      if (!visible.has(node.id)) return;
      treeRows.push({ node, depth });
      if (filtering || !collapsed.has(node.id))
        for (const child of children.get(node.id) ?? []) walk(child, depth + 1);
    }
    for (const node of children.get("") ?? []) walk(node, 0);
    // Broken historical ancestry stays visible rather than silently disappearing.
    for (const node of nodes) {
      if (visited.has(node.id)) continue;
      const ancestors = new Set<string>();
      let parent = node.parent_id;
      let hidden = false;
      while (parent && !ancestors.has(parent)) {
        if (visited.has(parent)) {
          hidden = true;
          break;
        }
        ancestors.add(parent);
        parent = byId.get(parent)?.parent_id ?? null;
      }
      if (!hidden) walk(node, 0);
    }
    const rows: TimelineRow[] = treeRows.flatMap((entry) =>
      entry.node.parent_id === null
        ? [
            ...(entry.node.round_no != null
              ? [{ heading: entry.node, depth: 0 }]
              : []),
            { axis: entry.node, depth: 0 },
            entry,
          ]
        : [entry]
    );
    if (!filtering) {
      for (const execution of unavailable) {
        const index = rows.findIndex(
          (entry) =>
            ("node" in entry
              ? (entry.node.round_no ?? 0)
              : "execution" in entry
                ? entry.execution.round_no
                : "heading" in entry
                  ? (entry.heading.round_no ?? 0)
                  : (entry.axis.round_no ?? 0)) > execution.round_no
        );
        rows.splice(index < 0 ? rows.length : index, 0, {
          execution,
          depth: 0,
        });
      }
    }
    return { rows, byId, children };
    // BodyCache mutates in place; its revision makes newly loaded text searchable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    nodes,
    search,
    kind,
    cache,
    collapsed,
    unavailable,
    searchRevision,
    filtering,
  ]);
  function pageAtEdge(element: HTMLElement, delta: number, margin: number) {
    if (!delta) return;
    const load = delta > 0 ? onEndReached : onStartReached;
    const distance =
      delta > 0
        ? element.scrollHeight - element.clientHeight - element.scrollTop
        : element.scrollTop;
    if (load && distance <= margin) {
      scrollAnchor.current = {
        rows,
        panelTop: element.getBoundingClientRect().top,
      };
      load();
    }
  }

  const focused = useRef<string | undefined>(undefined);
  useLayoutEffect(() => {
    const element = container.current;
    if (!element) return;
    if (initialFocus && focused.current !== initialFocus) {
      const index = rows.findIndex(
        (row) => "node" in row && row.node.id === initialFocus
      );
      if (index >= 0) {
        element.scrollTop = Math.max(0, (index - 2) * ROW_HEIGHT);
        focused.current = initialFocus;
      }
    }
    const anchor = scrollAnchor.current;
    const height = element.clientHeight || 800;
    // Virtual rows may be unmounted when a segment is prepended or evicted.
    // Keep a surviving visible row at the same offset across the window change.
    if (anchor && anchor.rows !== rows) {
      scrollAnchor.current = null;
      const top = lastTop.current;
      const first = Math.max(0, Math.floor(top / ROW_HEIGHT));
      const last = Math.min(
        anchor.rows.length - 1,
        first + Math.floor(height / ROW_HEIGHT)
      );
      const positions = new Map(rows.map((row, index) => [rowKey(row), index]));
      for (let i = last; i >= first; i--) {
        const next = positions.get(rowKey(anchor.rows[i]));
        if (next === undefined) continue;
        const panelShift =
          element.getBoundingClientRect().top - anchor.panelTop;
        element.scrollTop = Math.max(
          0,
          top + (next - i) * ROW_HEIGHT + panelShift
        );
        break;
      }
    }
    // A layout change can also clamp scrollTop without a user scroll.
    const top = element.scrollTop;
    lastTop.current = top;
    setViewport((current) =>
      current.top === top && current.height === height
        ? current
        : { top, height }
    );
  }, [rows, initialFocus]);

  function resetScroll() {
    scrollAnchor.current = null;
    lastTop.current = 0;
    if (container.current) container.current.scrollTop = 0;
    setViewport((previous) => ({ ...previous, top: 0 }));
  }
  const originNode = (node: TrajectoryNode) =>
    byId.get(node.execution_root_id ?? "") ??
    root ??
    (node.parent_id === null ? node : undefined);
  const roots = nodes.filter((node) => node.parent_id === null);
  const modelCalls =
    roots.length && roots.every((node) => node.model_call_count != null)
      ? roots.reduce((sum, node) => sum + node.model_call_count!, 0)
      : null;
  const start = Math.min(
    Math.max(0, rows.length - 1),
    Math.max(0, Math.floor((viewport.top - 150) / ROW_HEIGHT) - 10)
  );
  const finish = Math.min(
    rows.length,
    Math.ceil((viewport.top + viewport.height) / ROW_HEIGHT) + 10
  );
  const geometry = (node: TrajectoryNode) => {
    const base = originNode(node);
    const origin = base?.started_at ? Date.parse(base.started_at) : NaN;
    const duration = base?.duration_ms;
    if (
      !Number.isFinite(origin) ||
      duration == null ||
      duration <= 0 ||
      !node.started_at ||
      node.duration_ms == null
    )
      return null;
    const left = Math.min(
      100,
      Math.max(0, ((Date.parse(node.started_at) - origin) / duration) * 100)
    );
    return {
      left,
      width: Math.max(
        0.5,
        Math.min(100 - left, (node.duration_ms / duration) * 100)
      ),
    };
  };
  return (
    <div
      className="trajectory-timeline"
      ref={container}
      tabIndex={0}
      onScroll={(event) => {
        const target = event.currentTarget;
        const delta = target.scrollTop - lastTop.current;
        lastTop.current = target.scrollTop;
        setViewport({
          top: target.scrollTop,
          height: target.clientHeight || 800,
        });
        pageAtEdge(target, delta, 80);
      }}
      onWheel={(event) => {
        if (!event.ctrlKey) pageAtEdge(event.currentTarget, event.deltaY, 1);
      }}
      onTouchStart={(event) => {
        touchStart.current = {
          y: event.touches[0].clientY,
          top: event.currentTarget.scrollTop,
        };
      }}
      onTouchEnd={(event) => {
        const start = touchStart.current;
        touchStart.current = null;
        if (start && start.top === event.currentTarget.scrollTop) {
          const delta = start.y - event.changedTouches[0].clientY;
          if (Math.abs(delta) > 12) pageAtEdge(event.currentTarget, delta, 1);
        }
      }}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key === "ArrowDown" || event.key === "PageDown")
          pageAtEdge(event.currentTarget, 1, 1);
        if (event.key === "ArrowUp" || event.key === "PageUp")
          pageAtEdge(event.currentTarget, -1, 1);
      }}
    >
      <div className="trajectory-timeline-controls">
        <Input
          prefix={<Search size={14} />}
          aria-label={t("trajectory.nodeSearch")}
          placeholder={t("trajectory.nodeSearch")}
          value={search}
          onChange={(event) => {
            setSearch(event.target.value);
            resetScroll();
          }}
        />
        <div className="trajectory-tree-toolbar">
          <span>{t("trajectory.timeline")}</span>
          <Button
            className="trajectory-collapse-all !h-[22px] !w-[22px] !border-0 !p-0 !text-[#777]"
            aria-label={t(
              collapsed.size ? "trajectory.expandAll" : "trajectory.collapseAll"
            )}
            title={t(
              collapsed.size ? "trajectory.expandAll" : "trajectory.collapseAll"
            )}
            aria-expanded={collapsed.size === 0}
            onClick={() =>
              setCollapsed((previous) =>
                previous.size
                  ? new Set()
                  : new Set(
                      nodes
                        .filter(
                          (node) => (children.get(node.id)?.length ?? 0) > 0
                        )
                        .map((node) => node.id)
                    )
              )
            }
          >
            {collapsed.size ? (
              <ChevronsUpDown size={14} aria-hidden />
            ) : (
              <ChevronsDownUp size={14} aria-hidden />
            )}
          </Button>
        </div>
        <div className="trajectory-tree-filter">
          <span>
            {nodes.length} {t("trajectory.nodes")}
          </span>
          <Select
            variant="borderless"
            aria-label={t("trajectory.nodeType")}
            value={kind}
            onChange={(value) => {
              setKind(value);
              resetScroll();
            }}
            options={[
              { value: "", label: t("trajectory.allTypes") },
              ...["agent", "model", "tool", "phase"].map((value) => ({
                value,
                label: t(`trajectory.kinds.${value}`),
              })),
            ]}
          />
        </div>
      </div>
      <p
        className="trajectory-tree-hint"
        title={`${t("trajectory.searchScope")}: ${t(complete && !nodes.some((node) => node.round_no != null) && nodes.every((node) => node.input?.complete && node.output?.complete) ? "trajectory.currentExecution" : "trajectory.loadedRange")}`}
      >
        {t("trajectory.timelineHint")} · {t("trajectory.loadedRange")}
      </p>
      <div
        className="trajectory-timeline-rows"
        role="tree"
        aria-label={t("trajectory.timeline")}
      >
        {rows.length === 0 && (complete || nodes.length > 0) && (
          <Empty description={t("trajectory.noNodes")} />
        )}
        <div
          style={{ height: Math.min(start, rows.length) * ROW_HEIGHT }}
          aria-hidden
        />
        {rows.slice(start, finish).map((entry, localIndex) => {
          if ("execution" in entry) {
            const { execution } = entry;
            const readable = ["available", "partial"].includes(
              execution.availability
            );
            return (
              <div
                className="trajectory-timeline-row items-center px-3 text-xs text-gray-500"
                key={execution.trajectory_id}
                data-round={execution.round_no}
              >
                <span>
                  {t("trajectory.round", { number: execution.round_no })}
                </span>
                <span className="flex flex-wrap gap-x-1">
                  {readable && <span>{t("trajectory.noCapturedNodes")}</span>}
                  {execution.availability !== "available" && (
                    <span>
                      {t(`trajectory.availability.${execution.availability}`)}
                    </span>
                  )}
                </span>
                {readable && (
                  <TrajectoryStatus status={execution.business_status} />
                )}
              </div>
            );
          }
          if ("heading" in entry) {
            const node = entry.heading;
            const userInput = userInputPreview(node.input?.text);
            const core = agentCoreLabel(node);
            return (
              <div
                key={`heading:${node.id}`}
                className="trajectory-round-heading"
                data-round={node.round_no}
              >
                <strong>
                  {t("trajectory.round", { number: node.round_no })}
                </strong>
                <time>
                  {formatTraceTime(node.started_at).split(" ")[1] || "—"}
                </time>
                <TrajectoryStatus status={node.status} />
                {core && (
                  <span
                    className="shrink-0 text-xs text-gray-600"
                    title={t("trajectory.agentCore")}
                  >
                    {core}
                  </span>
                )}
                <span title={userInput}>{userInput || "—"}</span>
              </div>
            );
          }
          if ("axis" in entry)
            return (
              <div
                key={`axis:${entry.axis.id}`}
                className="trajectory-time-axis"
              >
                <span>{t("trajectory.callNode")}</span>
                <div>
                  <span>0 s</span>
                  <span>{nodeDuration(entry.axis.duration_ms)}</span>
                </div>
                <span>{t("trajectory.duration")}</span>
              </div>
            );
          const { node, depth } = entry;
          const index = start + localIndex;
          const hasChildren = (children.get(node.id)?.length ?? 0) > 0;
          const open = filtering || !collapsed.has(node.id);
          const bar = geometry(node);
          const failed = node.status === "failed" || node.status === "error";
          const rejectedCall =
            node.kind === "model" && !!node.tool_argument_rejection;
          let descendants = 0;
          for (
            let next = index + 1;
            next < rows.length && rows[next].depth > depth;
            next++
          )
            descendants++;
          const color =
            node.kind === "agent"
              ? "#7d99d8"
              : node.kind === "model"
                ? "#b29acf"
                : "#82b4b5";
          return (
            <div
              key={node.id}
              className={`trajectory-timeline-row cursor-pointer ${node.id === selected ? "is-selected" : ""} ${hasChildren ? "is-parent" : ""}`}
              onClick={() => onSelect(sourceById.get(node.id) ?? node)}
            >
              <div
                className="trajectory-tree-label"
                style={{ paddingLeft: Math.min(depth, 10) * 16 + 8 }}
              >
                {depth > 0 && (
                  <span
                    aria-hidden
                    className="trajectory-tree-connector"
                    style={{ left: Math.min(depth, 10) * 16 }}
                  />
                )}
                <button
                  className="trajectory-toggle"
                  aria-label={t(
                    open ? "trajectory.collapseNode" : "trajectory.expandNode",
                    { name: node.name }
                  )}
                  disabled={!hasChildren}
                  aria-expanded={hasChildren ? open : undefined}
                  onClick={(event) => {
                    event.stopPropagation();
                    setCollapsed((previous) => {
                      const next = new Set(previous);
                      if (next.has(node.id)) next.delete(node.id);
                      else next.add(node.id);
                      return next;
                    });
                  }}
                >
                  {hasChildren ? (
                    open ? (
                      <ChevronDown size={12} />
                    ) : (
                      <ChevronRight size={12} />
                    )
                  ) : null}
                </button>
                <button
                  role="treeitem"
                  aria-level={depth + 1}
                  aria-selected={node.id === selected}
                  className="trajectory-node-name flex min-w-0 items-center"
                  title={[
                    node.name,
                    rejectedCall && t("trajectory.argumentRejection.title"),
                    node.parent_id === null ? node.input?.text : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                >
                  <NodeIcon
                    kind={node.kind}
                    name={sourceById.get(node.id)?.name ?? node.name}
                  />
                  <span className="truncate">{node.name}</span>
                  {rejectedCall && (
                    <TriangleAlert
                      size={14}
                      className="shrink-0 text-[var(--color-warning-bold)]"
                      role="img"
                      aria-label={t(
                        node.tool_argument_rejection?.reason.startsWith(
                          "action_"
                        )
                          ? "trajectory.actionRejected"
                          : "trajectory.argumentRejection.title"
                      )}
                    />
                  )}
                  {failed && (
                    <>
                      <CircleX
                        size={14}
                        className="shrink-0 text-[var(--color-error)]"
                        aria-hidden
                      />
                      <span className="sr-only">{t("trajectory.error")}</span>
                    </>
                  )}
                  {node.kind === "agent" && (
                    <span className="trajectory-tree-version">
                      <AgentVersion
                        version={node.agent_version_no}
                        name={node.agent_version_name}
                      />
                    </span>
                  )}
                </button>
                {node.direct_child_count > 0 && (
                  <small>{node.direct_child_count}</small>
                )}
              </div>
              <button
                data-round={node.round_no}
                className="trajectory-time-cell"
                aria-label={`${node.name}: ${formatMetric(node.duration_ms)} ms`}
              >
                {bar && (
                  <>
                    <span
                      className="trajectory-time-bar"
                      style={{
                        left: `${bar.left}%`,
                        width: `${bar.width}%`,
                        background: color,
                        height: hasChildren ? 10 : 7,
                      }}
                    />
                    {hasChildren && open && descendants > 0 && (
                      <>
                        <span
                          className="trajectory-range-guide"
                          style={{
                            left: `${bar.left}%`,
                            height: descendants * 44 + 22,
                            color,
                          }}
                        />
                        <span
                          className="trajectory-range-guide"
                          style={{
                            left: `${bar.left + bar.width}%`,
                            height: descendants * 44 + 22,
                            color,
                          }}
                        />
                      </>
                    )}
                  </>
                )}
              </button>
              <span className="trajectory-row-duration">
                {nodeDuration(node.duration_ms)}
              </span>
            </div>
          );
        })}
        <div
          style={{ height: Math.max(0, rows.length - finish) * ROW_HEIGHT }}
          aria-hidden
        />
        <div ref={end} />
      </div>
      <footer
        className="trajectory-tree-footer"
        title={t("trajectory.loadedRange")}
      >
        <span aria-hidden />
        {t("trajectory.loadedModelCalls", {
          count: formatMetric(modelCalls, 0),
        })}
      </footer>
    </div>
  );
}
