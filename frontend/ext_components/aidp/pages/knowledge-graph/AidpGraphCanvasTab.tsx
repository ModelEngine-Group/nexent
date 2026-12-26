// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";
import { Focus, Group, Network, Tags, Minimize2 } from "lucide-react";
import { GraphNodeSwatch } from "./GraphNodeIcon";
import GraphGroupDetail from "./GraphGroupDetail";
import GraphPanel from "./GraphPanel";
import GraphStatistics from "./GraphStatistics";
import AidpGraphEdgeDetail, { EdgeBadge } from "./AidpGraphEdgeDetail";
import AidpGraphNodeDetail from "./AidpGraphNodeDetail";
import {
  indexVisibleGraph,
  loadedSources,
  searchScore,
} from "./utils/graphNodeDetail";

import {
  Alert,
  Button,
  Checkbox,
  Empty,
  Input,
  InputNumber,
  Segmented,
  Spin,
  Tag,
  Tooltip,
} from "antd";
import { ReloadOutlined, SearchOutlined } from "@ant-design/icons";

import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";

import AidpGraphCanvas, { type AidpGraphSelection } from "./AidpGraphCanvas";
import GraphOverview from "./GraphOverview";
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";
import GraphMapCanvas from "./GraphMapCanvas";
import { localMap, kinds } from "./utils/overview";
import { useAidpGraphCanvas } from "./hooks/useAidpGraphCanvas";
import {
  useAidpGraphStatistics,
  useGraphEdgeDetail,
  useGraphNodeDetail,
  useGraphRead,
  useGraphInvalidation,
} from "./hooks/useAidpGraphQueries";
import { projectGraph, type GraphView } from "./utils/graphView";
import { graphNodeColor } from "./utils/graphColors";
import {
  GRAPH_MAX_NODES,
  GRAPH_NODE_LIMIT,
  collapsibleNodeIds,
  computeNodeLevels,
} from "./utils/graphLevels";

interface AidpGraphCanvasTabProps {
  knowledgeBaseId: string;
  graphEnabled: boolean;
  defaultHop: number;
  emptyActions: React.ReactNode;
  documentCount?: number | null;
  chunkCount?: number | null;
  knowledgeScope?: string | null;
  initialChunkId?: string | null;
}

interface GraphVisit {
  item: AidpGraphSelection;
  view: GraphView;
}

// Only synthesized endpoints need a second request. All node attributes are optional.
const needsNodeDetail = (node: AidpGraphNode) =>
  node.name === node.id && !Object.keys(node.properties).length;

/**
 * "Graph canvas" tab: a full-bleed canvas with floating, collapsible panels.
 *
 * The canvas owns pan/zoom/keyboard interaction; the left statistics panel and
 * right detail panel float above it, so collapsing them gives the graph the
 * whole viewport (and fullscreen gives it the whole screen).
 */
const AidpGraphCanvasTab: React.FC<AidpGraphCanvasTabProps> = ({
  knowledgeBaseId,
  graphEnabled,
  defaultHop,
  emptyActions,
  documentCount,
  chunkCount,
  knowledgeScope,
  initialChunkId,
}) => {
  const { t } = useTranslation();
  const [hopOverride, setHopOverride] = useState<number | null>(null);
  const expansionHop = hopOverride ?? defaultHop;
  const canvas = useAidpGraphCanvas(
    knowledgeBaseId,
    graphEnabled,
    expansionHop,
    initialChunkId
  );
  const statsQuery = useAidpGraphStatistics(knowledgeBaseId, graphEnabled);

  const shellRef = useRef<HTMLDivElement | null>(null);
  const [short, setShort] = useState(false);
  const [compact, setCompact] = useState(false);
  const [stacked, setStacked] = useState(false);
  const [statsRequested, setStatsOpen] = useState(false);
  const [detailOpen, setDetailOpen] = useState(false);
  const [showRelations, setShowRelations] = useState(true);
  const [highlightType, setHighlightType] = useState<string | null>(null);
  const statsOpen = statsRequested && !(compact && detailOpen);
  useEffect(() => {
    const shell = shellRef.current;
    if (!shell) return;
    const observer = new ResizeObserver(([entry]) => {
      const width = entry.contentRect.width;
      if (!width) return;
      setCompact(width < 1060);
      setShort(entry.contentRect.height < 690);
      setStacked(width < 730);
    });
    observer.observe(shell);
    return () => observer.disconnect();
  }, []);

  const [overview, setOverview] = useState(false);
  const [target, setTarget] = useState<string>();
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [selection, setSelection] = useState<AidpGraphSelection | null>(null);
  const [history, setHistory] = useState<GraphVisit[]>([]);
  const [searchKeyword, setSearchKeyword] = useState("");
  const [searchTopk, setSearchTopk] = useState(10);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchError, setSearchError] = useState<Error | null>(null);
  const [searchResults, setSearchResults] = useState<AidpGraphNode[] | null>(
    null
  );
  const [selectedSearchIds, setSelectedSearchIds] = useState<string[]>([]);
  const readGraph = useGraphRead(knowledgeBaseId);
  const invalidateGraph = useGraphInvalidation(knowledgeBaseId);
  const searchRequest = useRef(0);
  const [immersive, setImmersive] = useState(false);
  const [fitSignal, setFitSignal] = useState(0);
  const canvasInsets = useMemo(
    () => ({
      left: stacked ? 38 : statsOpen ? 330 : 98,
      right: detailOpen && !stacked ? 448 : stacked ? 38 : 106,
      top: 16,
      bottom: stacked && (detailOpen || statsOpen) ? 310 : 56,
    }),
    [detailOpen, statsOpen, stacked]
  );

  useEffect(() => {
    const onChange = () => {
      setIsFullscreen(
        Boolean(document.fullscreenElement) &&
          document.fullscreenElement === shellRef.current
      );
    };
    document.addEventListener("fullscreenchange", onChange);
    return () => document.removeEventListener("fullscreenchange", onChange);
  }, []);

  useEffect(() => {
    if (!immersive) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setImmersive(false);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [immersive]);

  const toggleFullscreen = useCallback(async () => {
    const shell = shellRef.current;
    if (!shell) return;
    if (document.fullscreenElement) {
      await document.exitFullscreen();
      setFitSignal((current) => current + 1);
      return;
    }
    if (immersive) {
      setImmersive(false);
      setFitSignal((current) => current + 1);
      return;
    }
    if (shell.requestFullscreen) {
      try {
        await shell.requestFullscreen();
        setFitSignal((current) => current + 1);
        return;
      } catch {
        // Embedded webviews (including the in-app preview) may refuse the
        // native Fullscreen API; fall back to an in-page immersive overlay.
      }
    }
    setImmersive(true);
    setFitSignal((current) => current + 1);
  }, [immersive]);

  const fullscreenActive = isFullscreen || immersive;

  const [mode, setMode] = useState<GraphView>({ kind: "all" });
  const projected = useMemo(
    () =>
      projectGraph(canvas.nodes, canvas.edges, canvas.layout, mode, (count) =>
        t("aidpKnowledge.graphRelationCount", { count })
      ),
    [canvas.nodes, canvas.edges, canvas.layout, mode, t]
  );
  const loaded = useMemo(
    () => indexVisibleGraph(canvas.nodes, canvas.edges),
    [canvas.nodes, canvas.edges]
  );
  const visible = useMemo(
    () =>
      mode.kind === "all"
        ? loaded
        : indexVisibleGraph(
            projected.nodes,
            mode.kind === "groups"
              ? projected.edges.filter(
                  (e) =>
                    !projected.groups.has(e.source) &&
                    !projected.groups.has(e.target)
                )
              : projected.edges
          ),
    [loaded, mode.kind, projected]
  );
  const matchIds = useMemo(
    () => new Set(searchResults?.map((node) => node.id)),
    [searchResults]
  );
  const changeView = useCallback((next: GraphView) => {
    if (next.kind === "members" || next.kind === "groups") {
      setHistory([]);
      setSelection(null);
    }
    if (next.kind === "groups" && !next.expanded) setDetailOpen(false);
    setMode(next);
    setFitSignal((value) => value + 1);
  }, []);
  const openGroup = (ids: string[]) =>
    changeView({ kind: "members", ids: new Set(ids) });
  const selectedGroup =
    selection?.kind === "node" ? projected.groups.get(selection.id) : undefined;
  const focusId =
    selection?.kind === "node" && !selectedGroup ? selection.id : undefined;
  const expandedGroup = focusId
    ? projected.expandedByNode.get(focusId)
    : undefined;
  const toggleGroups = (roots: string[], member?: string) => {
    if (mode.kind !== "groups") return;
    const expanded = new Set(mode.expanded);
    for (const id of roots) {
      if (projected.groups.has(id)) expanded.add(id);
      else expanded.delete(id);
    }
    changeView({ kind: "groups", expanded });
    if (member) setSelection({ kind: "node", id: member });
  };
  const hiddenNeighbors = useMemo(() => {
    if (mode.kind !== "near") return;
    const counts = new Map<string, number>();
    for (const id of visible.byId.keys()) {
      const outside = new Set<string>();
      for (const { node } of loaded.links.get(id) ?? []) {
        if (!visible.byId.has(node.id)) outside.add(node.id);
      }
      if (outside.size) counts.set(id, outside.size);
    }
    return counts;
  }, [mode.kind, loaded, visible]);
  const legend = useMemo(() => {
    const totals = new Map<string, number>();
    const nodes = mode.kind === "groups" ? canvas.nodes : projected.nodes;
    for (const node of nodes)
      totals.set(node.type, (totals.get(node.type) ?? 0) + 1);
    return [...totals].sort(([a], [b]) => a.localeCompare(b));
  }, [mode.kind, canvas.nodes, projected.nodes]);
  const highlightedIds = useMemo(() => {
    if (!highlightType || !legend.some(([type]) => type === highlightType))
      return;
    const ids = new Set<string>();
    for (const node of projected.nodes) {
      const members = projected.groups.get(node.id);
      if (
        members
          ? members.some((id) => loaded.byId.get(id)?.type === highlightType)
          : node.type === highlightType
      )
        ids.add(node.id);
    }
    return ids;
  }, [highlightType, legend, loaded, projected]);

  const nodeLevels = useMemo(
    () => computeNodeLevels(canvas.nodes, canvas.edges, canvas.mainNodeIds),
    [canvas.edges, canvas.mainNodeIds, canvas.nodes]
  );
  const collapsibleIds = useMemo(
    () => collapsibleNodeIds(canvas.nodes, canvas.edges, nodeLevels),
    [canvas.edges, canvas.nodes, nodeLevels]
  );

  const nodeColors = useMemo(
    () =>
      Object.fromEntries(
        canvas.nodes.map((node) => [node.id, graphNodeColor(node.type)])
      ),
    [canvas.nodes]
  );

  const currentNode = focusId ? visible.byId.get(focusId) : null;
  const currentEdge =
    selection?.kind === "edge" ? visible.edgesById.get(selection.id) : null;
  const nodeDetail = useGraphNodeDetail(
    knowledgeBaseId,
    detailOpen ? currentNode?.id : undefined,
    !!currentNode && needsNodeDetail(currentNode)
  );
  const edgeDetail = useGraphEdgeDetail(
    knowledgeBaseId,
    detailOpen && currentEdge && !Object.keys(currentEdge.properties).length
      ? currentEdge
      : null
  );
  const selectedEdge = edgeDetail.data?.edge ?? currentEdge;
  const endpoint = (id: string) => {
    const local = loaded.byId.get(id);
    const extra = edgeDetail.data?.nodes.find((node) => node.id === id);
    if (!extra || !local) return local ?? extra;
    return {
      ...local,
      ...extra,
      name: extra.name === id ? local.name : extra.name,
      properties: { ...local.properties, ...extra.properties },
    };
  };
  const searchMatch = currentNode
    ? searchResults?.find((node) => node.id === currentNode.id)
    : undefined;
  const selectedNode = useMemo(() => {
    if (!currentNode) return null;
    const node = nodeDetail.data || currentNode;
    return {
      ...node,
      name: node.name === node.id ? currentNode.name : node.name,
      properties: {
        ...currentNode.properties,
        ...searchMatch?.properties,
        ...nodeDetail.data?.properties,
      },
    };
  }, [currentNode, nodeDetail.data, searchMatch]);

  const sources = useMemo(
    () => (selectedNode ? loadedSources(selectedNode, loaded) : []),
    [selectedNode, loaded]
  );
  const previousIndex = history.findLastIndex(
    ({ item }) =>
      (item.id !== selection?.id || item.kind !== selection?.kind) &&
      (item.kind === "node"
        ? loaded.byId.has(item.id)
        : loaded.edgesById.has(item.id))
  );
  const previous = history[previousIndex];
  const navigate = (next: AidpGraphSelection) => {
    if (
      !selection ||
      (selection.kind === next.kind && selection.id === next.id)
    )
      return;
    setHistory((visits) => [
      ...visits.slice(-49),
      { item: selection, view: mode },
    ]);
    if (next.kind === "node") {
      if (mode.kind === "near") changeView({ kind: "near", id: next.id });
      else if (!visible.byId.has(next.id) || projected.groups.has(next.id))
        changeView({ kind: "all" });
    }
    setSelection(next);
  };
  const navigateToNode = (id: string) =>
    navigate({ kind: "node", id, reveal: true });
  const goBack = () => {
    if (!previous) return;
    setHistory(history.slice(0, previousIndex));
    if (previous.view !== mode) changeView(previous.view);
    setSelection({ ...previous.item, reveal: true });
  };
  const previousName =
    previous?.item.kind === "node"
      ? loaded.byId.get(previous.item.id)?.name
      : undefined;

  const selectedSearchNodes = useMemo(
    () =>
      (searchResults || []).filter((node) =>
        selectedSearchIds.includes(node.id)
      ),
    [searchResults, selectedSearchIds]
  );

  const handleSearch = useCallback(async () => {
    const keyword = searchKeyword.trim();
    if (!keyword) return;
    const requestId = ++searchRequest.current;
    setSearchLoading(true);
    setSearchError(null);
    try {
      const result = await readGraph(["search", keyword, searchTopk], () =>
        aidpKnowledgeService.searchGraphNodes(
          knowledgeBaseId,
          keyword,
          searchTopk
        )
      );
      if (requestId !== searchRequest.current) return;
      const nodes = result.nodes || [];
      setSearchResults(nodes);
      setSelectedSearchIds(nodes[0] ? [nodes[0].id] : []);
    } catch (error) {
      if (requestId !== searchRequest.current) return;
      setSearchResults(null);
      setSelectedSearchIds([]);
      setSearchError(
        error instanceof Error ? error : new Error("Graph search failed")
      );
    } finally {
      if (requestId === searchRequest.current) setSearchLoading(false);
    }
  }, [knowledgeBaseId, readGraph, searchKeyword, searchTopk]);

  const clearSearch = useCallback(() => {
    searchRequest.current += 1;
    setSearchLoading(false);
    setSearchError(null);
    setSearchResults(null);
    setSelectedSearchIds([]);
  }, []);

  const handleSelectNode = useCallback(
    (node: AidpGraphNode, reveal = false) => {
      if (!detailOpen || mode.kind === "near")
        setFitSignal((value) => value + 1);
      setHistory([]);
      setDetailOpen(true);
      setSelection({ kind: "node", id: node.id, reveal });
      setMode((current) =>
        current.kind === "near" ? { kind: "near", id: node.id } : current
      );
    },
    [detailOpen, mode.kind]
  );

  const located = useRef<string | null>(null);
  useEffect(() => {
    if (!initialChunkId || located.current === initialChunkId || !canvas.loaded)
      return;
    const match = loaded.chunks.get(initialChunkId)?.[0];
    if (!match) return;
    const frame = requestAnimationFrame(() => {
      located.current = initialChunkId;
      handleSelectNode(match, true);
    });
    return () => cancelAnimationFrame(frame);
  }, [initialChunkId, canvas.loaded, loaded, handleSelectNode]);

  const handleSelectEdge = useCallback(
    (edge: AidpGraphEdge) => {
      if (!detailOpen) setFitSignal((value) => value + 1);
      setHistory([]);
      setDetailOpen(true);
      setSelection({ kind: "edge", id: edge.id });
    },
    [detailOpen]
  );

  const handleExpandNextLevel = useCallback(
    (node: AidpGraphNode) => {
      if (node.id !== focusId) handleSelectNode(node);
      if (mode.kind === "members" || mode.kind === "groups")
        setMode({ kind: "all" });
      if (mode.kind === "near") changeView({ kind: "near", id: node.id });
      void canvas.expandNextLevel(node.id);
    },
    [canvas, focusId, handleSelectNode, mode.kind, changeView]
  );

  const handleViewSearchSubgraph = useCallback(async () => {
    if (selectedSearchNodes.length === 0) return;
    if (!(await canvas.replaceWithMains(selectedSearchNodes, expansionHop)))
      return;
    setMode({ kind: "all" });
    handleSelectNode(selectedSearchNodes[0]);
    setFitSignal((current) => current + 1);
  }, [canvas, expansionHop, selectedSearchNodes, handleSelectNode]);

  const handleMergeSearchResults = useCallback(async () => {
    if (selectedSearchNodes.length === 0) return;
    if (!(await canvas.mergeWithMains(selectedSearchNodes, expansionHop)))
      return;
    setMode({ kind: "all" });
    handleSelectNode(selectedSearchNodes[0], true);
  }, [canvas, expansionHop, selectedSearchNodes, handleSelectNode]);

  const handleToggleSearchResult = useCallback(
    (nodeId: string, checked: boolean) => {
      setSelectedSearchIds((current) =>
        checked
          ? Array.from(new Set([...current, nodeId]))
          : current.filter((id) => id !== nodeId)
      );
    },
    []
  );

  const handleSelectAllSearchResults = useCallback(
    (checked: boolean) => {
      setSelectedSearchIds(
        checked ? (searchResults || []).map((node) => node.id) : []
      );
    },
    [searchResults]
  );

  const handleRefresh = useCallback(() => {
    setMode({ kind: "all" });
    setSelection(null);
    setHistory([]);
    clearSearch();
    setHighlightType(null);
    void invalidateGraph("none");
    void canvas.reload();
    void statsQuery.refetch({ cancelRefetch: false });
  }, [canvas, clearSearch, invalidateGraph, statsQuery]);

  const graphError = canvas.error
    ? getAidpErrorMessage(
        canvas.error,
        t,
        t("aidpKnowledge.graphCanvasLoadFailed")
      )
    : undefined;
  const statsError = statsQuery.isError
    ? getAidpErrorMessage(
        statsQuery.error,
        t,
        t("aidpKnowledge.graphStatisticsLoadFailed")
      )
    : undefined;
  const searchErrorText = searchError
    ? getAidpErrorMessage(searchError, t, t("aidpKnowledge.graphSearchFailed"))
    : undefined;

  const relationNames = useGraphRelationNames();
  const denseGraph = useMemo(
    () =>
      projected.nodes.length > 1500
        ? localMap(
            projected.nodes,
            projected.edges,
            projected.layout,
            relationNames.label
          )
        : undefined,
    [projected.nodes, projected.edges, projected.layout, relationNames]
  );
  const nodeTypeName = useCallback(
    (type: string) => {
      switch (type) {
        case "entity":
          return t("aidpKnowledge.graphNodeTypeEntity");
        case "text":
        case "original_text":
          return t("aidpKnowledge.graphNodeTypeChunk");
        case "event":
          return t("aidpKnowledge.graphNodeTypeEvent");
        default:
          return type;
      }
    },
    [t]
  );

  return (
    <div className="flex min-h-0 flex-col gap-2">
      <div
        ref={shellRef}
        className={`flex flex-col overflow-hidden rounded-lg border border-gray-200 bg-white shadow-sm ${
          immersive
            ? "fixed inset-0 z-[1000] h-screen w-screen rounded-none border-0 shadow-none"
            : isFullscreen
              ? "relative h-screen min-h-0"
              : "relative h-[clamp(600px,calc(100vh-275px),720px)]"
        }`}
      >
        <div className="flex shrink-0 items-center gap-3 border-b border-slate-100 px-3 py-2">
          <Segmented
            value={overview ? "full" : "local"}
            options={[
              { value: "local", label: t("aidpKnowledge.mapLocal") },
              { value: "full", label: t("aidpKnowledge.mapTab") },
            ]}
            onChange={(v) => setOverview(v === "full")}
          />
          {!overview && (
            <>
              <span className="text-xs tabular-nums text-slate-500">
                {t("aidpKnowledge.mapLoaded", { count: canvas.nodes.length })}
              </span>
              {canvas.remaining > 0 && (
                <Button
                  size="small"
                  loading={canvas.loading}
                  disabled={canvas.nodes.length >= canvas.maxNodes}
                  onClick={() => void canvas.loadMore()}
                >
                  {t(
                    canvas.nodes.length >= canvas.maxNodes
                      ? "aidpKnowledge.mapLimit"
                      : "aidpKnowledge.mapMore"
                  )}
                </Button>
              )}
              {selectedNode && !selectedGroup && (
                <Button
                  type="link"
                  size="small"
                  onClick={() => {
                    setTarget(selectedNode.id);
                    setOverview(true);
                  }}
                >
                  {t("aidpKnowledge.mapLocate")}
                </Button>
              )}
            </>
          )}
        </div>
        <GraphOverview
          key={knowledgeBaseId}
          active={overview}
          kb={knowledgeBaseId}
          target={target}
          onLocated={() => setTarget(undefined)}
          typeName={nodeTypeName}
          fullscreen={fullscreenActive}
          onToggleFullscreen={() => void toggleFullscreen()}
          statistics={
            <GraphPanel
              side="stats"
              open={statsRequested}
              stacked={stacked}
              loading={statsQuery.isFetching}
              title={t("aidpKnowledge.graphStatsTitle")}
              onToggle={setStatsOpen}
            >
              <GraphStatistics
                data={statsQuery.data}
                error={statsError}
                onRetry={() => void statsQuery.refetch()}
                documentCount={documentCount}
                chunkCount={chunkCount}
                knowledgeScope={knowledgeScope}
                nodeTypeName={nodeTypeName}
                loadedNodes={statsQuery.data?.total_node_count ?? 0}
                loadedEdges={statsQuery.data?.total_edge_count ?? 0}
              />
            </GraphPanel>
          }
          onExplore={async (node) => {
            setOverview(false);
            clearSearch();
            setStatsOpen(false);
            setHopOverride(1);
            if (await canvas.replaceWithMains([node], 1)) {
              setMode({ kind: "all" });
              handleSelectNode(node);
              setFitSignal((v) => v + 1);
            }
          }}
        />
        <div
          className="min-h-0 flex-1 flex-col"
          style={{ display: overview ? "none" : "flex" }}
        >
          <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-gray-100 bg-white px-3 py-2">
            <Segmented
              value={mode.kind}
              options={[
                {
                  label: t("aidpKnowledge.mapAllLocal"),
                  icon: !stacked && <Network size={14} className="inline" />,
                  value: "all",
                },
                {
                  label: t("aidpKnowledge.graphViewGroups"),
                  icon: !stacked && <Group size={14} className="inline" />,
                  value: "groups",
                },
                {
                  label: (
                    <Tooltip title={t("aidpKnowledge.graphNearHint")}>
                      <span>{t("aidpKnowledge.graphViewNear")}</span>
                    </Tooltip>
                  ),
                  icon: !stacked && <Focus size={14} className="inline" />,
                  value: "near",
                  disabled: !focusId,
                },
                ...(mode.kind === "members"
                  ? [
                      {
                        label: t("aidpKnowledge.graphGroupMembers", {
                          count: projected.nodes.length,
                        }),
                        value: "members",
                      },
                    ]
                  : []),
              ]}
              onChange={(value) => {
                if (value === "near" && focusId)
                  changeView({ kind: "near", id: focusId });
                if (value === "all" || value === "groups")
                  changeView({ kind: value });
              }}
            />
            <Input
              allowClear
              prefix={<SearchOutlined className="text-gray-400" />}
              value={searchKeyword}
              onChange={(event) => setSearchKeyword(event.target.value)}
              onPressEnter={() => void handleSearch()}
              placeholder={t("aidpKnowledge.graphSearchPlaceholder")}
              suffix={searchLoading ? <Spin size="small" /> : null}
              style={{
                width: stacked ? "100%" : 280,
                maxWidth: "100%",
                order: stacked ? 1 : 0,
              }}
            />
            <div
              className="flex flex-wrap items-center gap-2"
              style={{ order: stacked ? 2 : 0 }}
            >
              <label className="flex items-center gap-2 text-xs text-gray-500">
                {t("aidpKnowledge.graphExpandLevel")}
                <InputNumber
                  min={1}
                  max={3}
                  value={expansionHop}
                  precision={0}
                  onChange={(value) => setHopOverride(value)}
                  style={{ width: 64 }}
                />
              </label>
              <label className="flex items-center gap-2 text-xs text-gray-500">
                {t("aidpKnowledge.graphMaxNodes")}
                <InputNumber
                  min={100}
                  max={GRAPH_NODE_LIMIT}
                  step={100}
                  value={canvas.maxNodes}
                  onChange={(value) =>
                    canvas.setMaxNodes(Number(value) || GRAPH_MAX_NODES)
                  }
                  style={{ width: 84 }}
                />
              </label>
            </div>
            <Button
              aria-label={t("aidpKnowledge.graphShowRelations")}
              title={t("aidpKnowledge.graphShowRelations")}
              type={showRelations ? "primary" : "default"}
              ghost={showRelations}
              aria-pressed={showRelations}
              icon={<Tags size={15} />}
              onClick={() => setShowRelations((v) => !v)}
            >
              {!stacked && t("aidpKnowledge.graphShowRelations")}
            </Button>
            <Tooltip title={t("aidpKnowledge.refresh")}>
              <Button
                aria-label={t("aidpKnowledge.refresh")}
                className="ml-auto"
                icon={
                  <ReloadOutlined
                    spin={canvas.loading || statsQuery.isFetching}
                  />
                }
                onClick={handleRefresh}
              />
            </Tooltip>
          </div>

          <div className="relative min-h-0 flex-1">
            {legend.length > 0 && (
              <div className="absolute bottom-3 left-3 z-20 flex max-w-[calc(100%-188px)] items-center gap-1 overflow-x-auto rounded-lg border border-gray-200 bg-white p-1 shadow-sm">
                {legend.map(([type, count]) => (
                  <Tooltip
                    key={type}
                    title={t("aidpKnowledge.graphHighlightType", {
                      type: nodeTypeName(type),
                      count,
                    })}
                  >
                    <button
                      type="button"
                      aria-pressed={highlightType === type}
                      aria-label={nodeTypeName(type)}
                      onClick={() =>
                        setHighlightType((prev) =>
                          prev === type ? null : type
                        )
                      }
                      className="flex h-6 shrink-0 items-center gap-1.5 rounded-md px-1 text-xs text-gray-600 hover:bg-gray-50 aria-pressed:bg-blue-50 aria-pressed:text-blue-700"
                    >
                      <GraphNodeSwatch type={type} />
                      {!stacked && (
                        <>
                          {nodeTypeName(type)}
                          <span className="tabular-nums text-gray-500">
                            {count}
                          </span>
                        </>
                      )}
                    </button>
                  </Tooltip>
                ))}
              </div>
            )}
            {denseGraph ? (
              <div
                className="absolute inset-0"
                style={{
                  background:
                    "radial-gradient(#dae5f3 .85px,transparent .95px) 0 0 / 19px 19px",
                  right: detailOpen && !stacked ? 430 : 0,
                }}
              >
                <GraphMapCanvas
                  local
                  graph={denseGraph}
                  onEdge={(i) => handleSelectEdge(projected.edges[i])}
                  showRelations={showRelations}
                  selected={
                    selection?.kind === "node"
                      ? denseGraph.ids!.indexOf(selection.id)
                      : -1
                  }
                  tint={kinds.indexOf(highlightType ?? "")}
                  onSelect={(i) => {
                    if (i >= 0) handleSelectNode(projected.nodes[i]);
                    else {
                      setDetailOpen(false);
                      setSelection(null);
                    }
                  }}
                  onContext={(i) => {
                    const node = projected.nodes[i];
                    if (collapsibleIds.includes(node.id))
                      canvas.collapseNextLevel(node.id);
                    else handleExpandNextLevel(node);
                  }}
                  fullscreen={fullscreenActive}
                  onToggleFullscreen={() => void toggleFullscreen()}
                />
              </div>
            ) : (
              <AidpGraphCanvas
                showRelations={showRelations}
                hiddenNeighbors={hiddenNeighbors}
                highlightedIds={highlightedIds}
                layout={projected.layout}
                nodes={projected.nodes}
                edges={projected.edges}
                groups={projected.groups}
                matchIds={matchIds}
                selection={selection}
                onSelectNode={handleSelectNode}
                onSelectEdge={(edge) => {
                  const roots = [edge.source, edge.target].filter((id) =>
                    projected.groups.has(id)
                  );
                  if (roots.length) toggleGroups(roots);
                  else handleSelectEdge(edge);
                }}
                onExpandNextLevel={handleExpandNextLevel}
                onCollapseNextLevel={(nodeId) => {
                  canvas.collapseNextLevel(nodeId);
                }}
                collapsibleNodeIds={collapsibleIds}
                mainNodeIds={canvas.mainNodeIds}
                isFullscreen={fullscreenActive}
                onToggleFullscreen={() => void toggleFullscreen()}
                insets={canvasInsets}
                fitSignal={fitSignal}
                nodeColors={nodeColors}
                labels={{
                  zoomIn: t("aidpKnowledge.graphZoomIn"),
                  zoomOut: t("aidpKnowledge.graphZoomOut"),
                  fit: t("aidpKnowledge.graphFitView"),
                  fullscreen: t("aidpKnowledge.graphFullscreen"),
                  exitFullscreen: t("aidpKnowledge.graphExitFullscreen"),
                  canvasLabel: t("aidpKnowledge.graphCanvasAria"),
                  contextViewDetail: t("aidpKnowledge.graphContextViewDetail"),
                  contextExpand: t("aidpKnowledge.graphContextExpand", {
                    hop: expansionHop,
                  }),
                  contextCollapse: t("aidpKnowledge.graphContextCollapse"),
                }}
              />
            )}

            {canvas.loading && !canvas.loaded && (
              <div className="absolute inset-0 z-20 flex flex-col items-center justify-center gap-4 bg-white">
                <div className="h-2 w-[45%] overflow-hidden rounded bg-gray-100">
                  <div className="h-full w-1/3 animate-pulse rounded bg-blue-600" />
                </div>
                <p className="text-xs text-gray-500">
                  {t("aidpKnowledge.graphBuilding")}
                </p>
              </div>
            )}

            {searchResults && (
              <div className="absolute left-1/2 top-3 z-30 max-h-[260px] w-[min(560px,calc(100%-2rem))] -translate-x-1/2 overflow-y-auto rounded-lg border border-gray-200 bg-white/95 p-3 shadow-xl backdrop-blur">
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-3">
                    <span className="text-xs font-medium text-gray-700">
                      {t("aidpKnowledge.graphSearchResults", {
                        count: searchResults.length,
                      })}
                    </span>
                    {searchResults.length > 0 && (
                      <Checkbox
                        checked={
                          searchResults.length > 0 &&
                          selectedSearchIds.length === searchResults.length
                        }
                        indeterminate={
                          selectedSearchIds.length > 0 &&
                          selectedSearchIds.length < searchResults.length
                        }
                        onChange={(event) =>
                          handleSelectAllSearchResults(event.target.checked)
                        }
                      >
                        {t("aidpKnowledge.graphSelectAll")}
                      </Checkbox>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="text-[11px] text-gray-500">
                      {t("aidpKnowledge.graphSearchResultCount")}
                    </span>
                    <InputNumber
                      min={1}
                      max={100}
                      value={searchTopk}
                      onChange={(value) => setSearchTopk(Number(value) || 10)}
                      style={{ width: 60 }}
                    />
                    <Button
                      type="link"
                      size="small"
                      className="px-0"
                      onClick={clearSearch}
                    >
                      {t("common.close")}
                    </Button>
                  </div>
                </div>
                {searchResults.length === 0 ? (
                  <p className="text-xs text-gray-500">
                    {t("aidpKnowledge.graphSearchEmpty")}
                  </p>
                ) : (
                  <>
                    <div className="flex flex-col gap-1">
                      {searchResults.map((node) => (
                        <div
                          key={node.id}
                          className="flex items-center justify-between gap-2 rounded px-1 py-0.5 hover:bg-gray-50"
                        >
                          <div className="flex min-w-0 items-center gap-2">
                            <Checkbox
                              checked={selectedSearchIds.includes(node.id)}
                              onChange={(event) =>
                                handleToggleSearchResult(
                                  node.id,
                                  event.target.checked
                                )
                              }
                            />
                            <Tag color="blue" className="m-0">
                              {node.type}
                            </Tag>
                            <Tooltip
                              title={
                                <>
                                  {node.name}
                                  <br />
                                  {node.id}
                                </>
                              }
                            >
                              <span className="truncate text-xs text-gray-800">
                                {node.name}
                              </span>
                            </Tooltip>
                            {searchScore(node) !== undefined && (
                              <span className="shrink-0 text-[11px] text-gray-500">
                                {t("aidpKnowledge.graphSimilarity", {
                                  score: searchScore(node),
                                })}
                              </span>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-gray-100 pt-2">
                      <span className="text-[11px] text-gray-500">
                        {t("aidpKnowledge.graphSearchSelected", {
                          count: selectedSearchIds.length,
                        })}
                      </span>
                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          size="small"
                          disabled={selectedSearchNodes.length === 0}
                          onClick={() => void handleMergeSearchResults()}
                        >
                          {t("aidpKnowledge.graphAddSelectedToCanvas")}
                        </Button>
                        <Button
                          size="small"
                          type="primary"
                          disabled={selectedSearchNodes.length === 0}
                          onClick={() => void handleViewSearchSubgraph()}
                        >
                          {t("aidpKnowledge.graphViewSearchSubgraph")}
                        </Button>
                      </div>
                    </div>
                  </>
                )}
              </div>
            )}

            {searchErrorText && (
              <div className="absolute left-1/2 top-3 z-40 w-[min(520px,calc(100%-2rem))] -translate-x-1/2">
                <Alert type="error" showIcon title={searchErrorText} />
              </div>
            )}

            <GraphPanel
              side="stats"
              open={statsOpen}
              stacked={stacked}
              loading={statsQuery.isFetching}
              title={t("aidpKnowledge.graphStatsTitle")}
              badge={
                <Tooltip title={t("aidpKnowledge.graphFullStatisticsHint")}>
                  <Tag className="!m-0" color="blue">
                    {t("aidpKnowledge.graphViewAll")}
                  </Tag>
                </Tooltip>
              }
              onToggle={(open) => {
                if (open && compact) setDetailOpen(false);
                setStatsOpen(open);
                setFitSignal((v) => v + 1);
              }}
            >
              <GraphStatistics
                data={statsQuery.data}
                error={statsError}
                onRetry={() => void statsQuery.refetch()}
                documentCount={documentCount}
                chunkCount={chunkCount}
                knowledgeScope={knowledgeScope}
                nodeTypeName={nodeTypeName}
                loadedNodes={canvas.nodes.length}
                loadedEdges={canvas.edges.length}
              />
            </GraphPanel>

            <GraphPanel
              key={selection ? selection.kind + ":" + selection.id : "empty"}
              side="detail"
              inspector={!!selectedNode && !selectedGroup}
              open={detailOpen}
              stacked={stacked}
              loading={nodeDetail.isFetching || edgeDetail.isFetching}
              title={
                selectedGroup
                  ? t("aidpKnowledge.graphGroupTitle")
                  : selectedNode
                    ? t("aidpKnowledge.graphNodeDetailTitle")
                    : selectedEdge
                      ? t("aidpKnowledge.graphEdgeDetailTitle")
                      : t("aidpKnowledge.graphPanelDetail")
              }
              badge={selectedEdge ? <EdgeBadge edge={selectedEdge} /> : null}
              back={
                previous && (selectedNode || selectedEdge)
                  ? {
                      label: t(
                        previous.item.kind === "edge"
                          ? "aidpKnowledge.graphBackToEdge"
                          : "aidpKnowledge.graphBackToNode"
                      ),
                      onClick: goBack,
                    }
                  : undefined
              }
              onToggle={(open) => {
                setDetailOpen(open);
                setFitSignal((v) => v + 1);
              }}
            >
              {expandedGroup && (
                <Button
                  className="mb-3"
                  size="small"
                  icon={<Minimize2 size={14} />}
                  onClick={() => toggleGroups([expandedGroup], expandedGroup)}
                >
                  {t("aidpKnowledge.graphFoldGroup")}
                </Button>
              )}
              {selectedGroup ? (
                <GraphGroupDetail
                  ids={selectedGroup}
                  byId={loaded.byId}
                  typeName={nodeTypeName}
                  onIsolate={() => openGroup(selectedGroup)}
                  onExpand={(id) => toggleGroups([selectedGroup[0]], id)}
                />
              ) : selectedNode ? (
                <AidpGraphNodeDetail
                  compact={short || stacked}
                  back={
                    previous
                      ? {
                          label: t(
                            previous.item.kind === "edge"
                              ? "aidpKnowledge.graphBackToEdge"
                              : "aidpKnowledge.graphBackToNode"
                          ),
                          onClick: goBack,
                        }
                      : undefined
                  }
                  onClose={() => {
                    setDetailOpen(false);
                    setFitSignal((v) => v + 1);
                  }}
                  node={selectedNode}
                  typeName={nodeTypeName(selectedNode.type)}
                  knowledgeBaseId={knowledgeBaseId}
                  score={searchScore(searchMatch)}
                  links={visible.links.get(selectedNode.id) ?? []}
                  onNavigate={navigateToNode}
                  onRelation={(id) => navigate({ kind: "edge", id })}
                  sources={sources}
                  highlightedText={previousName}
                  nearby={mode.kind === "near"}
                  onToggleNearby={() =>
                    changeView(
                      mode.kind === "near"
                        ? { kind: "all" }
                        : { kind: "near", id: selectedNode.id }
                    )
                  }
                  detailError={nodeDetail.isError}
                />
              ) : selectedEdge ? (
                <AidpGraphEdgeDetail
                  edge={selectedEdge}
                  source={endpoint(selectedEdge.source)}
                  target={endpoint(selectedEdge.target)}
                  nodeTypeName={nodeTypeName}
                  chunks={loaded.chunks}
                  knowledgeBaseId={knowledgeBaseId}
                  onNavigate={navigateToNode}
                  detailError={edgeDetail.isError}
                />
              ) : (
                <div className="flex h-32 items-center justify-center text-center text-xs text-gray-500">
                  {t("aidpKnowledge.graphDetailEmpty")}
                </div>
              )}
            </GraphPanel>

            {graphError && (
              <div className="absolute bottom-20 left-1/2 z-40 w-[min(560px,calc(100%-2rem))] -translate-x-1/2">
                <Alert
                  type="error"
                  showIcon
                  title={graphError}
                  action={
                    <Button size="small" onClick={handleRefresh}>
                      {t("aidpKnowledge.refresh")}
                    </Button>
                  }
                />
              </div>
            )}

            {canvas.loading && canvas.nodes.length === 0 && (
              <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
                <div className="rounded-lg bg-white/90 px-6 py-4 shadow">
                  <Spin />
                </div>
              </div>
            )}
            {!canvas.loading && canvas.nodes.length === 0 && !graphError && (
              <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
                <div className="pointer-events-auto rounded-lg bg-white/90 px-8 py-6 shadow">
                  <Empty
                    description={t(
                      initialChunkId
                        ? "aidpKnowledge.graphChunkMissing"
                        : "aidpKnowledge.graphCanvasEmpty"
                    )}
                  />
                  {statsQuery.data?.total_node_count === 0 && emptyActions}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default AidpGraphCanvasTab;
