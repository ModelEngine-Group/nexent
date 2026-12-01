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

import {
  Alert,
  Button,
  Checkbox,
  Empty,
  Input,
  InputNumber,
  Select,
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
import AidpGraphMockNotice from "./AidpGraphMockNotice";
import { useAidpGraphCanvas } from "./hooks/useAidpGraphCanvas";
import { useAidpGraphStatistics } from "./hooks/useAidpGraphQueries";
import {
  GRAPH_UNKNOWN_COLOR,
  colorForIndex,
  type GraphLegendItem,
} from "./utils/graphColors";
import {
  GRAPH_MAX_NODES,
  collapsibleNodeIds,
  computeNodeLevels,
  maxNodeLevel,
} from "./utils/graphLevels";

interface AidpGraphCanvasTabProps {
  knowledgeBaseId: string;
  graphEnabled: boolean;
  documentCount?: number | null;
  chunkCount?: number | null;
  knowledgeScope?: string | null;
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
  const required = NODE_DETAIL_REQUIRED_KEYS[node.type];
  if (!required) {
    return Object.keys(node.properties).length === 0;
  }
  return required.some((key) => node.properties[key] === undefined);
};

const NODE_INFO_PROPERTY_KEYS = new Set([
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
  documentCount,
  chunkCount,
  knowledgeScope,
}) => {
  const { t } = useTranslation();
  const canvas = useAidpGraphCanvas(knowledgeBaseId, graphEnabled);
  const statsQuery = useAidpGraphStatistics(knowledgeBaseId, graphEnabled);

  const shellRef = useRef<HTMLDivElement | null>(null);
  const [statsOpen, setStatsOpen] = useState(true);
  const [detailOpen, setDetailOpen] = useState(true);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [selection, setSelection] = useState<AidpGraphSelection | null>(null);
  const [searchKeyword, setSearchKeyword] = useState("");
  const [searchTopk, setSearchTopk] = useState(10);
  const [searchHop, setSearchHop] = useState(1);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchError, setSearchError] = useState<Error | null>(null);
  const [searchResults, setSearchResults] = useState<AidpGraphNode[] | null>(
    null
  );
  const [selectedSearchIds, setSelectedSearchIds] = useState<string[]>([]);
  const [nodeDetail, setNodeDetail] = useState<AidpGraphNode | null>(null);
  const [nodeDetailLoading, setNodeDetailLoading] = useState(false);
  const nodeDetailRequestRef = useRef(0);
  const [edgeDetail, setEdgeDetail] = useState<AidpGraphEdge | null>(null);
  const [edgeDetailLoading, setEdgeDetailLoading] = useState(false);
  const edgeDetailRequestRef = useRef(0);
  const [immersive, setImmersive] = useState(false);
  const [fitSignal, setFitSignal] = useState(0);
  const [colorMode, setColorMode] = useState<string | null>(null);
  const canvasInsets = useMemo(
    () => ({
      left: statsOpen ? 276 : 98,
      right: detailOpen ? 312 : 106,
      top: 16,
      bottom: 56,
    }),
    [detailOpen, statsOpen]
  );

  useEffect(() => {
    if (!canvas.loaded) return;
    // A second fit after the initial data/shell settle avoids a partial view
    // when the canvas was measured before the graph positions were painted.
    const timer = window.setTimeout(
      () => setFitSignal((current) => current + 1),
      250
    );
    return () => window.clearTimeout(timer);
  }, [canvas.loaded]);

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

  const layout = canvas.layout;

  const nodeLevels = useMemo(
    () => computeNodeLevels(canvas.nodes, canvas.edges, canvas.mainNodeIds),
    [canvas.edges, canvas.mainNodeIds, canvas.nodes]
  );
  const deepestLevel = useMemo(() => maxNodeLevel(nodeLevels), [nodeLevels]);
  const unreachableCount = useMemo(
    () =>
      canvas.nodes.filter((node) => nodeLevels[node.id] === undefined).length,
    [canvas.nodes, nodeLevels]
  );
  const collapsibleIds = useMemo(
    () => collapsibleNodeIds(canvas.nodes, canvas.edges, nodeLevels),
    [canvas.edges, canvas.nodes, nodeLevels]
  );

  const categoricalOptions = useMemo(() => {
    const excluded = new Set([
      "description",
      "similarity",
      "score",
      "id",
      "node_id",
      "name",
      "term",
      "type",
    ]);
    const valuesByKey = new Map<string, Set<string>>();
    for (const node of canvas.nodes) {
      for (const [key, raw] of Object.entries(node.properties)) {
        if (excluded.has(key)) continue;
        if (!["string", "number", "boolean"].includes(typeof raw)) continue;
        const value = String(raw).trim();
        if (!value || value.length > 40) continue;
        if (!valuesByKey.has(key)) valuesByKey.set(key, new Set());
        valuesByKey.get(key)?.add(value);
      }
    }
    return Array.from(valuesByKey.entries())
      .filter(([, values]) => values.size >= 2 && values.size <= 12)
      .sort(
        (first, second) =>
          second[1].size - first[1].size || first[0].localeCompare(second[0])
      )
      .slice(0, 6)
      .map(([key, values]) => ({
        key,
        values: Array.from(values).sort((a, b) => a.localeCompare(b)),
      }));
  }, [canvas.nodes]);

  const effectiveColorMode = useMemo(() => {
    if (colorMode) return colorMode;
    // "type" is a normalized node field. Prefer it over a dynamic property such
    // as "category", which is only present in demo data and would imply an
    // unconfirmed classification.
    return "type";
  }, [colorMode]);

  const { nodeColors, legendItems } = useMemo(() => {
    const colorByValue = new Map<string, string>();
    const legend: GraphLegendItem[] = [];
    if (effectiveColorMode === "community") {
      const ids = Array.from(new Set(Object.values(layout.communities))).sort(
        (a, b) => a - b
      );
      ids.forEach((id, index) => {
        const key = `community:${id}`;
        const color = colorForIndex(index);
        colorByValue.set(key, color);
        legend.push({ key, label: `C${id + 1}`, color });
      });
    } else if (effectiveColorMode === "type") {
      const types = Array.from(
        new Set(canvas.nodes.map((node) => node.type || "unknown"))
      ).sort((a, b) => a.localeCompare(b));
      types.forEach((type, index) => {
        const color = colorForIndex(index);
        colorByValue.set(type, color);
        legend.push({ key: type, label: type, color });
      });
    } else if (effectiveColorMode === "level") {
      const levels = Array.from(
        new Set(
          canvas.nodes
            .map((node) => nodeLevels[node.id])
            .filter((value): value is number => value !== undefined)
        )
      ).sort((first, second) => first - second);
      levels.forEach((level, index) => {
        const key = `level:${level}`;
        const color = colorForIndex(index);
        colorByValue.set(key, color);
        legend.push({ key, label: `L${level}`, color });
      });
      if (canvas.nodes.some((node) => nodeLevels[node.id] === undefined)) {
        colorByValue.set("__unreachable__", GRAPH_UNKNOWN_COLOR);
        legend.push({
          key: "__unreachable__",
          label: t("aidpKnowledge.graphUnreachable"),
          color: GRAPH_UNKNOWN_COLOR,
        });
      }
    } else {
      const property = effectiveColorMode.slice("property:".length);
      const option = categoricalOptions.find((item) => item.key === property);
      (option?.values || []).forEach((value, index) => {
        const color = colorForIndex(index);
        colorByValue.set(value, color);
        legend.push({ key: value, label: `${property}: ${value}`, color });
      });
    }
    const colors: Record<string, string> = {};
    for (const node of canvas.nodes) {
      let key = "";
      if (effectiveColorMode === "community") {
        key = `community:${layout.communities[node.id] || 0}`;
      } else if (effectiveColorMode === "type") {
        key = node.type || "unknown";
      } else if (effectiveColorMode === "level") {
        key =
          nodeLevels[node.id] === undefined
            ? "__unreachable__"
            : `level:${nodeLevels[node.id]}`;
      } else {
        const property = effectiveColorMode.slice("property:".length);
        const raw = node.properties[property];
        key = raw === undefined || raw === null ? "" : String(raw);
      }
      colors[node.id] = colorByValue.get(key) || GRAPH_UNKNOWN_COLOR;
    }
    return { nodeColors: colors, legendItems: legend };
  }, [
    canvas.nodes,
    categoricalOptions,
    effectiveColorMode,
    layout.communities,
    nodeLevels,
    t,
  ]);

  const selectedNode = useMemo(() => {
    if (selection?.kind !== "node") return null;
    if (nodeDetail?.id === selection.id) return nodeDetail;
    return (
      canvas.nodes.find((node) => node.id === selection.id) ||
      searchResults?.find((node) => node.id === selection.id) ||
      null
    );
  }, [canvas.nodes, nodeDetail, searchResults, selection]);

  const selectedEdge: AidpGraphEdge | null = useMemo(() => {
    if (selection?.kind !== "edge") return null;
    if (edgeDetail?.id === selection.id) return edgeDetail;
    return canvas.edges.find((edge) => edge.id === selection.id) || null;
  }, [canvas.edges, edgeDetail, selection]);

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
    setSearchLoading(true);
    setSearchError(null);
    try {
      const result = await aidpKnowledgeService.searchGraphNodes(
        knowledgeBaseId,
        keyword,
        searchTopk
      );
      const nodes = result.nodes || [];
      setSearchResults(nodes);
      setSelectedSearchIds(nodes[0] ? [nodes[0].id] : []);
    } catch (error) {
      setSearchResults(null);
      setSelectedSearchIds([]);
      setSearchError(
        error instanceof Error ? error : new Error("Graph search failed")
      );
    } finally {
      setSearchLoading(false);
    }
  }, [knowledgeBaseId, searchKeyword, searchTopk]);

  const handleSelectNode = useCallback(
    (node: AidpGraphNode) => {
      setSelection({ kind: "node", id: node.id });
      setNodeDetail(null);
      setNodeDetailLoading(false);
      edgeDetailRequestRef.current += 1;
      setEdgeDetail(null);
      setEdgeDetailLoading(false);
      const requestId = ++nodeDetailRequestRef.current;
      if (!needsNodeDetail(node)) return;
      setNodeDetailLoading(true);
      void aidpKnowledgeService
        .getGraphNodes(knowledgeBaseId, {
          node_ids: [node.id],
          limit_begin: 0,
          limit_count: 1,
        })
        .then((result) => {
          if (requestId !== nodeDetailRequestRef.current) return;
          const detail = result.nodes?.[0];
          if (detail) setNodeDetail(detail);
        })
        .catch(() => {
          // Keep the already loaded node data; the detail card is still usable.
        })
        .finally(() => {
          if (requestId === nodeDetailRequestRef.current) {
            setNodeDetailLoading(false);
          }
        });
    },
    [knowledgeBaseId]
  );

  const handleSelectEdge = useCallback(
    (edge: AidpGraphEdge) => {
      setSelection({ kind: "edge", id: edge.id });
      setEdgeDetail(null);
      setEdgeDetailLoading(false);
      nodeDetailRequestRef.current += 1;
      setNodeDetail(null);
      setNodeDetailLoading(false);
      const requestId = ++edgeDetailRequestRef.current;
      if (Object.keys(edge.properties).length > 0) return;
      setEdgeDetailLoading(true);
      void aidpKnowledgeService
        .queryGraphEdges(knowledgeBaseId, 1000, {
          headNodeId: edge.source,
          tailNodeId: edge.target,
          containsCount: false,
        })
        .then((result) => {
          if (requestId !== edgeDetailRequestRef.current) return;
          const detail = result.edges.find((item) => item.id === edge.id);
          if (detail) setEdgeDetail(detail);
        })
        .catch(() => {
          // Keep the loaded edge data; do not turn a detail lookup into an error.
        })
        .finally(() => {
          if (requestId === edgeDetailRequestRef.current) {
            setEdgeDetailLoading(false);
          }
        });
    },
    [knowledgeBaseId]
  );

  const handleExpandNextLevel = useCallback(
    (node: AidpGraphNode) => {
      handleSelectNode(node);
      void canvas.expandNextLevel(node.id);
    },
    [canvas, handleSelectNode]
  );

  const handleCollapseSelected = useCallback(() => {
    if (selection?.kind !== "node") return;
    canvas.collapseNextLevel(selection.id);
  }, [canvas, selection]);

  const handleViewSearchSubgraph = useCallback(async () => {
    if (selectedSearchNodes.length === 0) return;
    await canvas.replaceWithMains(selectedSearchNodes, searchHop);
    setSelection({ kind: "node", id: selectedSearchNodes[0].id });
    setFitSignal((current) => current + 1);
  }, [canvas, searchHop, selectedSearchNodes]);

  const handleMergeSearchResults = useCallback(async () => {
    if (selectedSearchNodes.length === 0) return;
    await canvas.mergeWithMains(selectedSearchNodes, searchHop);
    setSelection({ kind: "node", id: selectedSearchNodes[0].id });
  }, [canvas, searchHop, selectedSearchNodes]);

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

  const handleExpandLayer = useCallback(() => {
    void canvas.expandNextLayer();
  }, [canvas]);

  const handleCollapseLayer = useCallback(() => {
    canvas.collapseOutermostLayer();
  }, [canvas]);

  const truncationText = useMemo(() => {
    if (!canvas.truncation) return null;
    return canvas.truncation.kind === "nodeCap"
      ? t("aidpKnowledge.graphTruncationNodeCap", {
          limit: canvas.truncation.limit,
          dropped: canvas.truncation.dropped,
        })
      : t("aidpKnowledge.graphTruncationSeedCap", {
          limit: canvas.truncation.limit,
          dropped: canvas.truncation.dropped,
        });
  }, [canvas.truncation, t]);

  const handleRefresh = useCallback(() => {
    setSelection(null);
    setSearchResults(null);
    setSelectedSearchIds([]);
    void canvas.reload();
    void statsQuery.refetch();
  }, [canvas, statsQuery]);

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
              {key}
            </dt>
            <dd className="break-words text-xs leading-5 text-gray-900">
              {displayValue(value)}
            </dd>
          </div>
        ))}
      </dl>
    );
  };

  const firstPropertyText = (
    properties: Record<string, unknown>,
    keys: string[]
  ): string | null => {
    for (const key of keys) {
      const value = properties[key];
      if (value === undefined || value === null || value === "") continue;
      if (Array.isArray(value) && value.length === 0) continue;
      return Array.isArray(value)
        ? value.map((item) => displayValue(item)).join(", ")
        : displayValue(value);
    }
    return null;
  };

  const nodeInfoRows = useMemo(() => {
    if (!selectedNode) return [];
    const properties = selectedNode.properties;
    const rows: Array<{ label: string; value: string }> = [
      { label: t("aidpKnowledge.graphNodeId"), value: selectedNode.id },
    ];
    const addRow = (labelKey: string, keys: string[]) => {
      const value = firstPropertyText(properties, keys);
      if (value) rows.push({ label: t(labelKey), value });
    };
    addRow("aidpKnowledge.graphNodeLabel", ["labels", "tags", "label"]);
    addRow("aidpKnowledge.graphNodeCategory", ["category"]);
    return rows;
  }, [selectedNode, t]);

  const nodeAttributeRows = useMemo(() => {
    if (!selectedNode) return [];
    const properties = selectedNode.properties;
    const rows: Array<{ label: string; value: string }> = [];
    const addRow = (labelKey: string, keys: string[]) => {
      const value = firstPropertyText(properties, keys);
      if (value) rows.push({ label: t(labelKey), value });
    };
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
  }, [selectedNode, t]);

  const remainingNodeProperties = useMemo(() => {
    if (!selectedNode) return [];
    return Object.entries(selectedNode.properties).filter(
      ([key]) => !NODE_INFO_PROPERTY_KEYS.has(key)
    );
  }, [selectedNode]);

  return (
    <div className="flex min-h-0 flex-col gap-2">
      <AidpGraphMockNotice title={t("aidpKnowledge.graphMockBannerTitle")}>
        {t("aidpKnowledge.graphMockBannerBody")}
      </AidpGraphMockNotice>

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
            value={searchHop}
            onChange={(value) => setSearchHop(Number(value) || 1)}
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
        <div className="shrink-0 border-b border-gray-50 bg-white px-3 pb-1">
          <p className="text-[10px] leading-4 text-red-600">
            {t("aidpKnowledge.graphSearchScopeNote")}
          </p>
          <p className="text-[10px] leading-4 text-gray-500">
            {t("aidpKnowledge.graphNodeLimitNote")}
          </p>
        </div>

        <div className="relative min-h-0 flex-1">
          <AidpGraphCanvas
            layout={layout}
            nodes={canvas.nodes}
            edges={canvas.edges}
            selection={selection}
            onSelectNode={handleSelectNode}
            onSelectEdge={handleSelectEdge}
            onExpandNextLevel={handleExpandNextLevel}
            onCollapseNextLevel={(nodeId) => {
              canvas.collapseNextLevel(nodeId);
            }}
            collapsibleNodeIds={collapsibleIds}
            mainNodeIds={canvas.mainNodeIds}
            nodeLevels={nodeLevels}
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
              contextExpand: t("aidpKnowledge.graphContextExpand"),
              contextCollapse: t("aidpKnowledge.graphContextCollapse"),
            }}
          />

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
                    onClick={() => {
                      setSearchResults(null);
                      setSelectedSearchIds([]);
                    }}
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
                          <Tooltip title={node.id}>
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
            <aside className="absolute left-3 top-3 z-20 flex max-h-[calc(100%-1.5rem)] w-[262px] flex-col overflow-hidden rounded-lg border border-gray-200 bg-white/95 shadow-xl backdrop-blur">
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
                  <h4 className="mb-1 flex items-center justify-between text-[11px] font-medium text-gray-600">
                    <span>{t("aidpKnowledge.graphNodeTypes")}</span>
                    <span className="text-gray-400">
                      {t("aidpKnowledge.graphTopKHint")}
                    </span>
                  </h4>
                  {fullNodeTypes.length === 0 ? (
                    <p className="text-[11px] text-gray-400">{UNKNOWN}</p>
                  ) : (
                    <div className="flex flex-wrap gap-1">
                      {fullNodeTypes.slice(0, 6).map(([type, count]) => (
                        <span
                          key={type}
                          className="rounded bg-gray-50 px-1.5 py-0.5 text-[11px] text-gray-700"
                        >
                          {type} {count}
                        </span>
                      ))}
                      {fullNodeTypes.length > 6 && (
                        <span className="rounded bg-gray-50 px-1.5 py-0.5 text-[11px] text-gray-500">
                          +{fullNodeTypes.length - 6}
                        </span>
                      )}
                    </div>
                  )}
                </section>

                <section>
                  <h4 className="mb-1 flex items-center justify-between text-[11px] font-medium text-gray-600">
                    <span>{t("aidpKnowledge.graphEdgeTypes")}</span>
                    <span className="text-gray-400">
                      {t("aidpKnowledge.graphTopKHint")}
                    </span>
                  </h4>
                  {fullEdgeTypes.length === 0 ? (
                    <p className="text-[11px] text-gray-400">{UNKNOWN}</p>
                  ) : (
                    <div className="flex flex-wrap gap-1">
                      {fullEdgeTypes.slice(0, 6).map(([relation, count]) => (
                        <span
                          key={relation}
                          className="rounded bg-gray-50 px-1.5 py-0.5 text-[11px] text-gray-700"
                        >
                          {relation} {count}
                        </span>
                      ))}
                      {fullEdgeTypes.length > 6 && (
                        <span className="rounded bg-gray-50 px-1.5 py-0.5 text-[11px] text-gray-500">
                          +{fullEdgeTypes.length - 6}
                        </span>
                      )}
                    </div>
                  )}
                </section>

                <section className="border-t border-gray-100 pt-2">
                  <div className="mb-1 flex items-center justify-between text-[11px]">
                    <span className="font-medium text-gray-600">
                      {t("aidpKnowledge.graphLevelRange", {
                        min: 0,
                        max: deepestLevel,
                      })}
                    </span>
                    <span className="text-gray-500">
                      {t("aidpKnowledge.graphMainCount", {
                        count: canvas.mainNodeIds.length,
                      })}
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-1">
                    <Button
                      size="small"
                      loading={canvas.expandingKey === "layer"}
                      onClick={handleExpandLayer}
                    >
                      {t("aidpKnowledge.graphExpandNextLayer")}
                    </Button>
                    <Button
                      size="small"
                      disabled={deepestLevel === 0}
                      onClick={handleCollapseLayer}
                    >
                      {t("aidpKnowledge.graphCollapseOutermost")}
                    </Button>
                  </div>
                  {unreachableCount > 0 && (
                    <p className="mt-1 text-[10px] text-amber-600">
                      {t("aidpKnowledge.graphUnreachableCount", {
                        count: unreachableCount,
                      })}
                    </p>
                  )}
                  {truncationText && (
                    <p className="mt-1 text-[10px] leading-4 text-red-600">
                      {truncationText}
                    </p>
                  )}
                </section>

                <section className="border-t border-gray-100 pt-2">
                  <div className="mb-1 flex items-center gap-2 text-[11px]">
                    <span className="text-gray-500">
                      {t("aidpKnowledge.graphColorBy")}
                    </span>
                    <Select
                      size="small"
                      value={effectiveColorMode}
                      onChange={(value) => setColorMode(String(value))}
                      options={[
                        {
                          value: "community",
                          label: t("aidpKnowledge.graphColorByCommunity"),
                        },
                        {
                          value: "type",
                          label: t("aidpKnowledge.graphColorByType"),
                        },
                        {
                          value: "level",
                          label: t("aidpKnowledge.graphColorByLevel"),
                        },
                        ...categoricalOptions.map((option) => ({
                          value: `property:${option.key}`,
                          label: t("aidpKnowledge.graphColorByProperty", {
                            name: option.key,
                          }),
                        })),
                      ]}
                      style={{ width: 150 }}
                    />
                  </div>
                  {effectiveColorMode.startsWith("property:") && (
                    <p className="mb-1 text-[10px] leading-4 text-red-600">
                      {t("aidpKnowledge.graphColorPropertyMockNote")}
                    </p>
                  )}
                  <div className="flex flex-wrap gap-x-2 gap-y-1">
                    {legendItems.slice(0, 8).map((item) => (
                      <span
                        key={item.key}
                        className="inline-flex items-center gap-1 text-[10px] text-gray-600"
                      >
                        <i
                          className="inline-block h-2 w-2 rounded-full"
                          style={{ backgroundColor: item.color }}
                        />
                        {item.label}
                      </span>
                    ))}
                  </div>
                  <p className="mt-1 text-[10px] text-gray-500">
                    {t("aidpKnowledge.graphShapeLegend")}: ○ entity · ◇ event ·
                    □ original_text
                  </p>
                </section>

                <div className="border-t border-gray-100 pt-2 text-[10px] leading-4 text-gray-500">
                  {t("aidpKnowledge.graphCurrentSubgraphFooter", {
                    nodes: canvas.nodes.length,
                    edges: canvas.edges.length,
                  })}
                </div>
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
                <h3 className="truncate text-xs font-semibold text-gray-800">
                  {selectedNode
                    ? selectedNode.name
                    : selectedEdge
                      ? t("aidpKnowledge.graphEdgeDetailTitle")
                      : t("aidpKnowledge.graphPanelDetail")}
                </h3>
                {(nodeDetailLoading || edgeDetailLoading) && (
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
                    <div className="flex flex-wrap items-center gap-1">
                      <Tag color="blue" className="m-0">
                        {selectedNode.type}
                      </Tag>
                      {canvas.mainNodeIds.includes(selectedNode.id) && (
                        <Tag color="gold" className="m-0">
                          {t("aidpKnowledge.graphMainNode")}
                        </Tag>
                      )}
                      {nodeLevels[selectedNode.id] !== undefined ? (
                        <Tag className="m-0">
                          {t("aidpKnowledge.graphLevelTag", {
                            level: nodeLevels[selectedNode.id],
                          })}
                        </Tag>
                      ) : (
                        <Tag color="default" className="m-0">
                          {t("aidpKnowledge.graphUnreachable")}
                        </Tag>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        size="small"
                        loading={
                          canvas.expandingKey === `node:${selectedNode.id}`
                        }
                        onClick={() => handleExpandNextLevel(selectedNode)}
                      >
                        {t("aidpKnowledge.graphExpandNode")}
                      </Button>
                      {collapsibleIds.includes(selectedNode.id) && (
                        <Button size="small" onClick={handleCollapseSelected}>
                          {t("aidpKnowledge.graphCollapseNode")}
                        </Button>
                      )}
                    </div>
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
                            selectedEdge.relation,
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
              <div className="rounded-lg bg-white/90 px-8 py-6 shadow">
                <Empty description={t("aidpKnowledge.graphCanvasEmpty")} />
              </div>
            </div>
          )}
        </div>
      </div>

      <p className="text-[11px] leading-4 text-gray-500">
        {t("aidpKnowledge.graphCanvasHint")}
      </p>
    </div>
  );
};

export default AidpGraphCanvasTab;
