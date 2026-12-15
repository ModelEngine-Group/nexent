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
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";
import { useParams, useRouter } from "next/navigation";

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
import {
  CloseOutlined,
  LeftOutlined,
  ReloadOutlined,
  RightOutlined,
  SearchOutlined,
} from "@ant-design/icons";

import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";

import AidpGraphCanvas, { type AidpGraphSelection } from "./AidpGraphCanvas";
import { useAidpGraphCanvas } from "./hooks/useAidpGraphCanvas";
import {
  useAidpGraphStatistics,
  useGraphEdgeDetail,
  useGraphNodeDetail,
  useGraphRead,
  useGraphInvalidation,
} from "./hooks/useAidpGraphQueries";
import { projectGraph, type GraphView } from "./utils/graphView";
import { GRAPH_UNKNOWN_COLOR } from "./utils/graphColors";
import {
  GRAPH_MAX_NODES,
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

const UNKNOWN = "-";

const NODE_DETAIL_REQUIRED_KEYS: Record<string, string[]> = {
  entity: ["chunk_ids"],
  event: ["chunk_ids"],
  original_text: ["doc_id", "chunk_id"],
};

/**
 * A subgraph node normally carries all attrs, but nodes synthesized from an
 * edge endpoint can be bare stubs. Only fetch the node detail endpoint when a
 * contract field is genuinely missing; otherwise the loaded node is enough.
 */
const needsNodeDetail = (node: AidpGraphNode): boolean => {
  if (node.type === "entity" && node.properties.is_standard !== undefined)
    return false;
  const required = NODE_DETAIL_REQUIRED_KEYS[node.type];
  if (!required) {
    return Object.keys(node.properties).length === 0;
  }
  return required.some((key) => node.properties[key] === undefined);
};

const NODE_INFO_PROPERTY_KEYS = new Set([
  "id",
  "name",
  "type",
  "node_type",
  "text",
  "score",
  "labels",
  "tags",
  "label",
  "category",
  "description",
  "entity_id",
  "entityId",
  "entity_type",
  "entityType",
  "file_path",
  "filePath",
  "node_status",
  "nodeStatus",
  "status",
  "chunk_ids",
  "doc_id",
  "chunk_id",
  "is_standard",
  "term_code",
]);

const displayValue = (value: unknown): string => {
  if (value === undefined || value === null || value === "") return UNKNOWN;
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  try {
    return JSON.stringify(value);
  } catch {
    return UNKNOWN;
  }
};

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
  const relations = useGraphRelationNames();
  const router = useRouter();
  const params = useParams();
  const locale = (params?.locale as string) || "zh";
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
  const [statsOpen, setStatsOpen] = useState(true);
  const [detailOpen, setDetailOpen] = useState(true);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [selection, setSelection] = useState<AidpGraphSelection | null>(null);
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
      left: statsOpen ? 330 : 98,
      right: detailOpen ? 312 : 106,
      top: 16,
      bottom: 56,
    }),
    [detailOpen, statsOpen]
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
  const matchIds = useMemo(
    () => new Set(searchResults?.map((node) => node.id)),
    [searchResults]
  );
  const changeView = useCallback((next: GraphView) => {
    setMode(next);
    if (next.kind !== "near") setSelection(null);
    setFitSignal((value) => value + 1);
  }, []);
  const openGroup = (ids: string[]) =>
    changeView({ kind: "members", ids: new Set(ids) });
  const focusId = selection?.kind === "node" ? selection.id : undefined;

  const nodeLevels = useMemo(
    () => computeNodeLevels(canvas.nodes, canvas.edges, canvas.mainNodeIds),
    [canvas.edges, canvas.mainNodeIds, canvas.nodes]
  );
  const collapsibleIds = useMemo(
    () => collapsibleNodeIds(canvas.nodes, canvas.edges, nodeLevels),
    [canvas.edges, canvas.nodes, nodeLevels]
  );

  const nodeColors = useMemo(() => {
    const colors: Record<string, string> = {};
    for (const node of canvas.nodes) {
      const type = node.type || "unknown";
      colors[node.id] =
        type === "entity"
          ? "#6BB6F2"
          : type === "event"
            ? "#F5C542"
            : type === "original_text" || type === "text"
              ? "#9B6DFF"
              : GRAPH_UNKNOWN_COLOR;
    }
    return colors;
  }, [canvas.nodes]);

  const currentNode =
    selection?.kind === "node"
      ? canvas.nodes.find((node) => node.id === selection.id)
      : null;
  const currentEdge =
    selection?.kind === "edge"
      ? canvas.edges.find((edge) => edge.id === selection.id)
      : null;
  const nodeDetail = useGraphNodeDetail(
    knowledgeBaseId,
    detailOpen && currentNode && needsNodeDetail(currentNode)
      ? currentNode
      : null
  );
  const edgeDetail = useGraphEdgeDetail(
    knowledgeBaseId,
    detailOpen && currentEdge && !Object.keys(currentEdge.properties).length
      ? currentEdge
      : null
  );
  const selectedEdge = edgeDetail.data ?? currentEdge;
  const selectedNode = useMemo(() => {
    if (selection?.kind !== "node") return null;
    const match = searchResults?.find((node) => node.id === selection.id);
    const node = nodeDetail.data || currentNode || match;
    if (!node) return null;
    return {
      ...node,
      properties: {
        ...currentNode?.properties,
        ...match?.properties,
        ...nodeDetail.data?.properties,
      },
    };
  }, [currentNode, nodeDetail.data, searchResults, selection]);

  const nodeName = useCallback(
    (nodeId: string): string =>
      canvas.nodes.find((node) => node.id === nodeId)?.name ||
      searchResults?.find((node) => node.id === nodeId)?.name ||
      nodeId,
    [canvas.nodes, searchResults]
  );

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

  const handleSelectNode = useCallback((node: AidpGraphNode) => {
    setSelection({ kind: "node", id: node.id });
  }, []);

  const handleSelectEdge = useCallback((edge: AidpGraphEdge) => {
    setSelection({ kind: "edge", id: edge.id });
  }, []);

  const handleExpandNextLevel = useCallback(
    (node: AidpGraphNode) => {
      handleSelectNode(node);
      if (mode.kind === "members") setMode({ kind: "all" });
      if (mode.kind === "near") changeView({ kind: "near", id: node.id });
      void canvas.expandNextLevel(node.id);
    },
    [canvas, handleSelectNode, mode.kind, changeView]
  );

  const handleViewSearchSubgraph = useCallback(async () => {
    if (selectedSearchNodes.length === 0) return;
    setMode({ kind: "all" });
    await canvas.replaceWithMains(selectedSearchNodes, expansionHop);
    setSelection({ kind: "node", id: selectedSearchNodes[0].id });
    setFitSignal((current) => current + 1);
  }, [canvas, expansionHop, selectedSearchNodes]);

  const handleMergeSearchResults = useCallback(async () => {
    if (selectedSearchNodes.length === 0) return;
    setMode({ kind: "all" });
    await canvas.mergeWithMains(selectedSearchNodes, expansionHop);
    setSelection({ kind: "node", id: selectedSearchNodes[0].id });
  }, [canvas, expansionHop, selectedSearchNodes]);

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
    clearSearch();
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

  const fullNodeTypes = Object.entries(statsQuery.data?.node_statistics || {});
  const fullEdgeTypes = Object.entries(statsQuery.data?.edge_statistics || {});

  const renderPropertyEntries = (entries: [string, unknown][]) => {
    if (entries.length === 0) {
      return (
        <p className="text-xs text-gray-500">
          {t("aidpKnowledge.graphNoAttributes")}
        </p>
      );
    }
    return (
      <dl className="grid grid-cols-1 gap-x-3 gap-y-2">
        {entries.map(([key, value]) => (
          <div key={key} className="min-w-0">
            <dt className="break-all text-[11px] leading-5 text-gray-500">
              {key === "is_terminology"
                ? t("aidpKnowledge.graphEdgeIsTerminology")
                : key === "text"
                  ? t("aidpKnowledge.graphEdgeText")
                  : key}
            </dt>
            <dd className="break-words text-xs leading-5 text-gray-900">
              {typeof value === "boolean"
                ? t(value ? "common.yes" : "common.no")
                : displayValue(value)}
            </dd>
          </div>
        ))}
      </dl>
    );
  };

  const firstPropertyText = useCallback(
    (properties: Record<string, unknown>, keys: string[]): string | null => {
      for (const key of keys) {
        const value = properties[key];
        if (value === undefined || value === null || value === "") continue;
        if (Array.isArray(value) && value.length === 0) continue;
        if (typeof value === "boolean")
          return t(value ? "common.yes" : "common.no");
        return Array.isArray(value)
          ? value.map((item) => displayValue(item)).join(", ")
          : displayValue(value);
      }
      return null;
    },
    [t]
  );

  const sourceFileId = selectedNode
    ? firstPropertyText(selectedNode.properties, [
        "doc_id",
        "file_uuid",
        "fileUuid",
      ])
    : null;
  const sourceChunkId = selectedNode
    ? firstPropertyText(selectedNode.properties, ["chunk_id", "chunkId"])
    : null;
  const sourceFileName = selectedNode
    ? firstPropertyText(selectedNode.properties, [
        "file_name",
        "fileName",
        "original_file_name",
        "originalFileName",
      ])
    : null;
  const canOpenSource = Boolean(sourceFileId && sourceChunkId);

  const handleOpenSource = useCallback(() => {
    if (!sourceFileId || !sourceChunkId) return;
    const search = new URLSearchParams({
      kb: knowledgeBaseId,
      file: sourceFileId,
      chunk: sourceChunkId,
    });
    if (sourceFileName) search.set("name", sourceFileName);
    router.push(`/${locale}/knowledges/detail/file?${search.toString()}`);
  }, [
    knowledgeBaseId,
    locale,
    router,
    sourceChunkId,
    sourceFileId,
    sourceFileName,
  ]);

  const nodeTypeName = useCallback(
    (type: string) => {
      switch (type) {
        case "entity":
          return t("aidpKnowledge.graphNodeTypeEntity");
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

  const nodeInfoRows = useMemo(() => {
    if (!selectedNode) return [];
    const properties = selectedNode.properties;
    const rows: Array<{ label: string; value: string }> = [
      { label: t("aidpKnowledge.graphNodeId"), value: selectedNode.id },
      {
        label: t("aidpKnowledge.graphColorByType"),
        value: nodeTypeName(selectedNode.type),
      },
    ];
    const addRow = (labelKey: string, keys: string[]) => {
      const value = firstPropertyText(properties, keys);
      if (value) rows.push({ label: t(labelKey), value });
    };
    addRow("aidpKnowledge.graphNodeLabel", ["labels", "tags", "label"]);
    addRow("aidpKnowledge.graphNodeCategory", ["category"]);
    return rows;
  }, [firstPropertyText, nodeTypeName, selectedNode, t]);

  const nodeAttributeRows = useMemo(() => {
    if (!selectedNode) return [];
    const properties = selectedNode.properties;
    const rows: Array<{ label: string; value: string }> = [];
    const addRow = (labelKey: string, keys: string[]) => {
      const value = firstPropertyText(properties, keys);
      if (value) rows.push({ label: t(labelKey), value });
    };
    if (properties.text !== selectedNode.name) {
      addRow("aidpKnowledge.graphNodeText", ["text"]);
    }
    addRow("aidpKnowledge.graphNodeScore", ["score"]);
    addRow("aidpKnowledge.graphNodeDescription", ["description"]);
    addRow("aidpKnowledge.graphEntityId", ["entity_id", "entityId"]);
    addRow("aidpKnowledge.graphEntityType", ["entity_type", "entityType"]);
    addRow("aidpKnowledge.graphFilePath", ["file_path", "filePath"]);
    addRow("aidpKnowledge.graphNodeStatus", [
      "node_status",
      "nodeStatus",
      "status",
    ]);
    addRow("aidpKnowledge.graphNodeDocId", ["doc_id"]);
    addRow("aidpKnowledge.graphNodeChunkId", ["chunk_id"]);
    addRow("aidpKnowledge.graphNodeChunkIds", ["chunk_ids"]);
    addRow("aidpKnowledge.graphNodeIsStandard", ["is_standard"]);
    addRow("aidpKnowledge.graphNodeTermCode", ["term_code"]);
    return rows;
  }, [firstPropertyText, selectedNode, t]);

  const remainingNodeProperties = useMemo(() => {
    if (!selectedNode) return [];
    return Object.entries(selectedNode.properties).filter(
      ([key]) => !NODE_INFO_PROPERTY_KEYS.has(key)
    );
  }, [selectedNode]);

  return (
    <div className="flex min-h-0 flex-col gap-2">
      <div
        ref={shellRef}
        className={`flex flex-col overflow-hidden rounded-lg border border-gray-200 bg-white shadow-sm ${
          immersive
            ? "fixed inset-0 z-[1000] h-screen w-screen rounded-none border-0 shadow-none"
            : isFullscreen
              ? "relative h-screen min-h-0"
              : "relative h-[calc(100vh-330px)] min-h-[600px]"
        }`}
      >
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-gray-100 bg-white px-3 py-2">
          <Segmented
            value={mode.kind}
            options={[
              { label: t("aidpKnowledge.graphViewAll"), value: "all" },
              { label: t("aidpKnowledge.graphViewGroups"), value: "groups" },
              {
                label: (
                  <Tooltip title={t("aidpKnowledge.graphNearHint")}>
                    <span>{t("aidpKnowledge.graphViewNear")}</span>
                  </Tooltip>
                ),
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
            style={{ width: 280, maxWidth: "100%" }}
          />
          <span className="text-xs text-gray-500">
            {t("aidpKnowledge.graphExpandLevel")}
          </span>
          <InputNumber
            min={1}
            max={3}
            value={expansionHop}
            precision={0}
            onChange={(value) => setHopOverride(value)}
            style={{ width: 64 }}
          />
          <span className="text-xs text-gray-500">
            {t("aidpKnowledge.graphMaxNodes")}
          </span>
          <InputNumber
            min={100}
            max={2000}
            step={100}
            value={canvas.maxNodes}
            onChange={(value) =>
              canvas.setMaxNodes(Number(value) || GRAPH_MAX_NODES)
            }
            style={{ width: 84 }}
          />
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
          {mode.kind === "groups" && (
            <div className="pointer-events-none absolute bottom-4 left-1/2 z-10 -translate-x-1/2 rounded-full border border-slate-200 bg-white/95 px-3 py-1 text-xs text-slate-600 shadow-sm">
              {t("aidpKnowledge.graphGroupsHint", {
                count: projected.nodes.length,
              })}
            </div>
          )}
          <AidpGraphCanvas
            layout={projected.layout}
            nodes={projected.nodes}
            edges={projected.edges}
            groups={projected.groups}
            matchIds={matchIds}
            selection={selection}
            onSelectNode={(node) => {
              const members = projected.groups.get(node.id);
              if (members) openGroup(members);
              else handleSelectNode(node);
            }}
            onSelectEdge={(edge) => {
              const source = projected.groups.get(edge.source);
              const target = projected.groups.get(edge.target);
              if (source && target) openGroup([...source, ...target]);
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
                          {(node.properties.score ??
                            node.properties.similarity) !== undefined && (
                            <span className="shrink-0 text-[11px] text-gray-500">
                              {t("aidpKnowledge.graphSimilarity", {
                                score: displayValue(
                                  node.properties.score ??
                                    node.properties.similarity
                                ),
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

          {statsOpen ? (
            <aside className="absolute left-3 top-3 z-20 flex max-h-[calc(100%-1.5rem)] w-[300px] flex-col overflow-hidden rounded-lg border border-gray-200 bg-white/95 shadow-xl backdrop-blur">
              <div className="flex items-center justify-between border-b border-gray-100 px-3 py-2">
                <h3 className="text-xs font-semibold text-gray-800">
                  {t("aidpKnowledge.graphStatsTitle")}
                </h3>
                <Button
                  type="text"
                  size="small"
                  aria-label={t("aidpKnowledge.graphCloseStats")}
                  icon={<CloseOutlined />}
                  onClick={() => setStatsOpen(false)}
                />
              </div>
              <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
                <section>
                  <h4 className="mb-2 text-[11px] font-medium text-gray-600">
                    {t("aidpKnowledge.graphBasicInfo")}
                  </h4>
                  <dl className="space-y-1 text-[11px]">
                    {[
                      [
                        t("aidpKnowledge.graphKnowledgeScope"),
                        knowledgeScope || UNKNOWN,
                      ],
                      [
                        t("aidpKnowledge.graphTotalNodes"),
                        statsQuery.data?.total_node_count ?? UNKNOWN,
                      ],
                      [
                        t("aidpKnowledge.graphTotalEdges"),
                        statsQuery.data?.total_edge_count ?? UNKNOWN,
                      ],
                      [
                        t("aidpKnowledge.graphDocumentCount"),
                        documentCount ?? UNKNOWN,
                      ],
                      [
                        t("aidpKnowledge.graphChunkCount"),
                        chunkCount ?? UNKNOWN,
                      ],
                    ].map(([label, value]) => (
                      <div
                        key={String(label)}
                        className="flex items-center justify-between gap-2"
                      >
                        <dt className="text-gray-500">{label}</dt>
                        <dd className="truncate text-gray-900">
                          {String(value)}
                        </dd>
                      </div>
                    ))}
                  </dl>
                  {statsError && (
                    <p className="mt-1 text-[10px] text-red-600">
                      {statsError}
                    </p>
                  )}
                </section>

                <section>
                  <h4 className="mb-2 text-[11px] font-medium text-gray-600">
                    {t("aidpKnowledge.graphNodeTypes")}
                  </h4>
                  {fullNodeTypes.length === 0 ? (
                    <p className="text-[11px] text-gray-400">{UNKNOWN}</p>
                  ) : (
                    <div className="flex flex-wrap gap-1">
                      {fullNodeTypes.slice(0, 6).map(([type, count]) => (
                        <span
                          key={type}
                          className="inline-flex items-center gap-1 rounded border border-gray-200 px-1.5 py-0.5 text-[11px] text-gray-700"
                        >
                          <i
                            className="h-1.5 w-1.5 rounded-full"
                            style={{
                              backgroundColor:
                                type === "entity"
                                  ? "#6BB6F2"
                                  : type === "event"
                                    ? "#F5C542"
                                    : "#9B6DFF",
                            }}
                          />
                          {nodeTypeName(type)} {count}
                        </span>
                      ))}
                    </div>
                  )}
                </section>

                <section>
                  <h4 className="mb-1 text-[11px] font-medium text-gray-600">
                    {t("aidpKnowledge.graphEdgeTypes")}
                  </h4>
                  {fullEdgeTypes.length === 0 ? (
                    <p className="text-[11px] text-gray-400">{UNKNOWN}</p>
                  ) : (
                    <div className="flex flex-wrap gap-1">
                      {fullEdgeTypes.slice(0, 6).map(([relation, count]) => (
                        <Tooltip
                          key={relation}
                          title={relations.full(relation)}
                        >
                          <span className="inline-flex max-w-full gap-1 rounded border border-gray-200 px-1.5 py-0.5 text-[11px] text-gray-700">
                            <span className="truncate">
                              {relations.label(relation)}
                            </span>{" "}
                            {count}
                          </span>
                        </Tooltip>
                      ))}
                    </div>
                  )}
                </section>
              </div>
            </aside>
          ) : (
            <button
              type="button"
              className="absolute left-0 top-1/2 z-30 flex -translate-y-1/2 flex-col items-center gap-1 rounded-r-lg border border-l-0 border-gray-200 bg-white px-1.5 py-3 text-xs text-gray-700 shadow-lg hover:bg-gray-50"
              title={t("aidpKnowledge.graphExpandStats")}
              aria-label={t("aidpKnowledge.graphExpandStats")}
              onClick={() => setStatsOpen(true)}
            >
              <RightOutlined />
              <span className="[writing-mode:vertical-rl]">
                {t("aidpKnowledge.graphPanelStats")}
              </span>
            </button>
          )}

          {detailOpen ? (
            <aside className="absolute right-3 top-3 z-20 flex max-h-[calc(100%-8rem)] w-[282px] flex-col overflow-hidden rounded-lg border border-gray-200 bg-white/95 shadow-xl backdrop-blur">
              <div className="flex items-center justify-between gap-2 border-b border-gray-100 px-3 py-2">
                <Tooltip title={selectedNode?.name}>
                  <h3 className="truncate text-xs font-semibold text-gray-800">
                    {selectedNode
                      ? selectedNode.name
                      : selectedEdge
                        ? t("aidpKnowledge.graphEdgeDetailTitle")
                        : t("aidpKnowledge.graphPanelDetail")}
                  </h3>
                </Tooltip>
                {(nodeDetail.isFetching || edgeDetail.isFetching) && (
                  <Spin size="small" />
                )}
                <Button
                  type="text"
                  size="small"
                  aria-label={t("aidpKnowledge.graphCloseDetail")}
                  icon={<CloseOutlined />}
                  onClick={() => setDetailOpen(false)}
                />
              </div>
              <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
                {selectedNode ? (
                  <>
                    <section>
                      <h4 className="mb-2 text-[11px] font-medium text-gray-600">
                        {t("aidpKnowledge.graphNodeInfo")}
                      </h4>
                      <dl className="space-y-1">
                        {nodeInfoRows.map((row) => (
                          <div
                            key={row.label}
                            className="flex items-start justify-between gap-2"
                          >
                            <dt className="shrink-0 text-[11px] text-gray-500">
                              {row.label}
                            </dt>
                            <dd className="break-all text-right text-xs text-gray-900">
                              {row.value}
                            </dd>
                          </div>
                        ))}
                      </dl>
                    </section>
                    {(nodeAttributeRows.length > 0 ||
                      remainingNodeProperties.length > 0) && (
                      <section className="border-t border-gray-100 pt-2">
                        <h4 className="mb-1 text-[11px] font-medium text-gray-600">
                          {t("aidpKnowledge.graphAttributes")}
                        </h4>
                        {nodeAttributeRows.length > 0 && (
                          <dl className="space-y-1">
                            {nodeAttributeRows.map((row) => (
                              <div
                                key={row.label}
                                className="flex items-start justify-between gap-2"
                              >
                                <dt className="shrink-0 text-[11px] text-gray-500">
                                  {row.label}
                                </dt>
                                <dd className="break-all text-right text-xs text-gray-900">
                                  {row.value}
                                </dd>
                              </div>
                            ))}
                          </dl>
                        )}
                        {remainingNodeProperties.length > 0 && (
                          <div
                            className={
                              nodeAttributeRows.length > 0 ? "mt-1" : ""
                            }
                          >
                            {renderPropertyEntries(remainingNodeProperties)}
                          </div>
                        )}
                      </section>
                    )}
                    {selectedNode.type !== "original_text" &&
                      !canOpenSource &&
                      Array.isArray(selectedNode.properties.chunk_ids) &&
                      selectedNode.properties.chunk_ids.length > 0 && (
                        <p className="rounded border border-red-200 bg-red-50 px-2 py-1 text-[10px] leading-4 text-red-600">
                          {t("aidpKnowledge.graphEntityViewGap")}
                        </p>
                      )}
                    {selectedNode.type === "original_text" && canOpenSource && (
                      <Button
                        size="small"
                        className="w-full"
                        onClick={handleOpenSource}
                      >
                        {t("aidpKnowledge.graphOpenChunk")}
                      </Button>
                    )}
                  </>
                ) : selectedEdge ? (
                  <>
                    <section>
                      <h4 className="mb-2 text-[11px] font-medium text-gray-600">
                        {t("aidpKnowledge.graphEdgeInfo")}
                      </h4>
                      <dl className="space-y-1">
                        {[
                          [t("aidpKnowledge.graphEdgeId"), selectedEdge.id],
                          [
                            t("aidpKnowledge.graphEdgeSource"),
                            nodeName(selectedEdge.source),
                          ],
                          [
                            t("aidpKnowledge.graphEdgeRelation"),
                            relations.full(selectedEdge.relation),
                          ],
                          [
                            t("aidpKnowledge.graphEdgeTarget"),
                            nodeName(selectedEdge.target),
                          ],
                        ].map(([label, value]) => (
                          <div
                            key={String(label)}
                            className="flex items-start justify-between gap-2"
                          >
                            <dt className="shrink-0 text-[11px] text-gray-500">
                              {label}
                            </dt>
                            <dd className="break-all text-right text-xs text-gray-900">
                              {String(value)}
                            </dd>
                          </div>
                        ))}
                      </dl>
                    </section>
                    <section className="border-t border-gray-100 pt-2">
                      <h4 className="mb-1 text-[11px] font-medium text-gray-600">
                        {t("aidpKnowledge.graphAttributes")}
                      </h4>
                      {renderPropertyEntries(
                        Object.entries(selectedEdge.properties || {})
                      )}
                    </section>
                  </>
                ) : (
                  <div className="flex h-32 items-center justify-center text-center text-xs text-gray-500">
                    {t("aidpKnowledge.graphDetailEmpty")}
                  </div>
                )}
              </div>
            </aside>
          ) : (
            <button
              type="button"
              className="absolute right-0 top-1/2 z-30 flex -translate-y-1/2 flex-col items-center gap-1 rounded-l-lg border border-r-0 border-gray-200 bg-white px-1.5 py-3 text-xs text-gray-700 shadow-lg hover:bg-gray-50"
              title={t("aidpKnowledge.graphExpandDetail")}
              aria-label={t("aidpKnowledge.graphExpandDetail")}
              onClick={() => setDetailOpen(true)}
            >
              <LeftOutlined />
              <span className="[writing-mode:vertical-rl]">
                {t("aidpKnowledge.graphPanelDetail")}
              </span>
            </button>
          )}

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
                <Empty description={t("aidpKnowledge.graphCanvasEmpty")} />
                {statsQuery.data?.total_node_count === 0 && emptyActions}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default AidpGraphCanvasTab;
