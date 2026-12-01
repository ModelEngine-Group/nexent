// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { Button, Tooltip } from "antd";
import {
  CompressOutlined,
  FullscreenExitOutlined,
  FullscreenOutlined,
  ZoomInOutlined,
  ZoomOutOutlined,
} from "@ant-design/icons";

import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";

import { GRAPH_UNKNOWN_COLOR } from "./utils/graphColors";
import type { GraphLayout } from "./utils/graphLayout";

const MIN_SCALE = 0.12;
const MAX_SCALE = 4;
const FIT_PADDING = 32;

/**
 * Chart palette from the UI specification, in category order. Node fill encodes
 * the detected community so clusters are visually distinct; node shape encodes
 * the node type (circle = entity, diamond = event, square = text).
 */
const TYPE_SHAPES: Record<string, "circle" | "diamond" | "square"> = {
  entity: "circle",
  event: "diamond",
  original_text: "square",
  text: "square",
  chunk: "circle",
  unknown: "circle",
};

const EDGE_COLOR = "#94A3B8";
const EDGE_SELECTED_COLOR = "#0067D1";

export interface AidpGraphSelection {
  kind: "node" | "edge";
  id: string;
}

interface ViewTransform {
  scale: number;
  tx: number;
  ty: number;
}

interface AidpGraphCanvasProps {
  layout: GraphLayout;
  nodes: AidpGraphNode[];
  edges: AidpGraphEdge[];
  selection: AidpGraphSelection | null;
  onSelectNode: (node: AidpGraphNode) => void;
  onSelectEdge: (edge: AidpGraphEdge) => void;
  onExpandNextLevel: (node: AidpGraphNode) => void;
  onCollapseNextLevel: (nodeId: string) => void;
  /** Nodes that currently have a deeper visible neighbour to collapse. */
  collapsibleNodeIds: string[];
  /** Level-0 anchor nodes. */
  mainNodeIds: string[];
  /** Global shortest-hop level per node, used for display badges. */
  nodeLevels: Record<string, number>;
  isFullscreen: boolean;
  onToggleFullscreen: () => void;
  /** Viewport space covered by floating panels/toolbars, in CSS pixels. */
  insets: { left: number; right: number; top: number; bottom: number };
  /** Increment to request a refit after a panel/fullscreen change. */
  fitSignal: number;
  /** Fill colour per node for the selected colour dimension. */
  nodeColors: Record<string, string>;
  labels: {
    zoomIn: string;
    zoomOut: string;
    fit: string;
    fullscreen: string;
    exitFullscreen: string;
    canvasLabel: string;
    contextViewDetail: string;
    contextExpand: string;
    contextCollapse: string;
  };
}

const shorten = (value: string, max = 10): string =>
  value.length > max ? `${value.slice(0, max)}…` : value;

/**
 * Real canvas-style SVG viewport.
 *
 * The SVG is only the viewport; the graph lives in a much larger world and is
 * transformed by `translate(tx ty) scale(scale)`. Wheel zoom is registered as a
 * non-passive listener so it zooms the graph instead of the browser page, and
 * the focused canvas consumes +/-/0/arrow keys. Dragging the background pans.
 */
const AidpGraphCanvas: React.FC<AidpGraphCanvasProps> = ({
  layout,
  nodes,
  edges,
  selection,
  onSelectNode,
  onSelectEdge,
  onExpandNextLevel,
  onCollapseNextLevel,
  collapsibleNodeIds,
  mainNodeIds,
  nodeLevels,
  isFullscreen,
  onToggleFullscreen,
  insets,
  fitSignal,
  nodeColors,
  labels,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    tx: number;
    ty: number;
  } | null>(null);
  const [viewport, setViewport] = useState({ width: 0, height: 0 });
  const [view, setView] = useState<ViewTransform>({
    scale: 1,
    tx: 0,
    ty: 0,
  });
  const [contextMenu, setContextMenu] = useState<{
    node: AidpGraphNode;
    x: number;
    y: number;
  } | null>(null);
  const initialFitPendingRef = useRef(true);
  const userInteractedRef = useRef(false);

  const markUserInteraction = useCallback(() => {
    userInteractedRef.current = true;
    initialFitPendingRef.current = false;
  }, []);
  const fittedRef = useRef(false);
  const lastFitSignalRef = useRef(fitSignal);

  useEffect(() => {
    const element = containerRef.current;
    if (!element) return;
    const observer = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (!rect || rect.width <= 0 || rect.height <= 0) return;
      setViewport({ width: rect.width, height: rect.height });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!contextMenu) return;
    const close = (event: PointerEvent) => {
      const target = event.target;
      if (
        menuRef.current &&
        target instanceof Node &&
        menuRef.current.contains(target)
      ) {
        return;
      }
      setContextMenu(null);
    };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [contextMenu]);

  const clampScale = useCallback(
    (value: number) => Math.min(MAX_SCALE, Math.max(MIN_SCALE, value)),
    []
  );

  const zoomAt = useCallback(
    (viewportX: number, viewportY: number, factor: number) => {
      setView((current) => {
        const scale = clampScale(current.scale * factor);
        const worldX = (viewportX - current.tx) / current.scale;
        const worldY = (viewportY - current.ty) / current.scale;
        return {
          scale,
          tx: viewportX - worldX * scale,
          ty: viewportY - worldY * scale,
        };
      });
    },
    [clampScale]
  );

  const fitView = useCallback(() => {
    if (nodes.length === 0 || viewport.width <= 0 || viewport.height <= 0) {
      return;
    }
    let minX = Number.POSITIVE_INFINITY;
    let maxX = Number.NEGATIVE_INFINITY;
    let minY = Number.POSITIVE_INFINITY;
    let maxY = Number.NEGATIVE_INFINITY;
    for (const node of nodes) {
      const point = layout.positions[node.id];
      if (!point) continue;
      const radius = layout.radius[node.id] || 14;
      minX = Math.min(minX, point.x - radius);
      maxX = Math.max(maxX, point.x + radius);
      minY = Math.min(minY, point.y - radius);
      maxY = Math.max(maxY, point.y + radius);
    }
    if (!Number.isFinite(minX) || !Number.isFinite(minY)) return;
    const contentWidth = Math.max(1, maxX - minX);
    const contentHeight = Math.max(1, maxY - minY);
    const availableWidth = Math.max(
      120,
      viewport.width - insets.left - insets.right - FIT_PADDING * 2
    );
    const availableHeight = Math.max(
      120,
      viewport.height - insets.top - insets.bottom - FIT_PADDING * 2
    );
    const scale = clampScale(
      Math.min(availableWidth / contentWidth, availableHeight / contentHeight)
    );
    const centerX = (minX + maxX) / 2;
    const centerY = (minY + maxY) / 2;
    const viewCenterX =
      insets.left + (viewport.width - insets.left - insets.right) / 2;
    const viewCenterY =
      insets.top + (viewport.height - insets.top - insets.bottom) / 2;
    setView({
      scale,
      tx: viewCenterX - centerX * scale,
      ty: viewCenterY - centerY * scale,
    });
  }, [
    clampScale,
    insets.bottom,
    insets.left,
    insets.right,
    insets.top,
    layout.positions,
    layout.radius,
    nodes,
    viewport,
  ]);

  const fitViewRef = useRef<() => void>(() => undefined);
  useEffect(() => {
    fitViewRef.current = fitView;
  }, [fitView]);

  useEffect(() => {
    if (nodes.length === 0) {
      fittedRef.current = false;
      initialFitPendingRef.current = true;
      userInteractedRef.current = false;
      return;
    }
    if (viewport.width <= 0 || viewport.height <= 0) return;
    // Fit once on the first usable viewport, or when an explicit fit signal
    // arrives (fullscreen / user action). A panel resize or an expand/collapse
    // must not reset the user's zoom and pan.
    const signalChanged = fitSignal !== lastFitSignalRef.current;
    if (fittedRef.current && !signalChanged) return;
    lastFitSignalRef.current = fitSignal;
    const timer = window.setTimeout(() => {
      fitView();
      fittedRef.current = true;
    }, 120);
    return () => window.clearTimeout(timer);
  }, [fitSignal, fitView, nodes.length, viewport.height, viewport.width]);

  useEffect(() => {
    if (nodes.length === 0 || !initialFitPendingRef.current) return;
    // The shell can settle at different sizes during the first frames (tabs,
    // panels, dev overlay). Retry the initial fit briefly; any real user action
    // cancels the retries so the camera is never stolen afterwards.
    const timers = [120, 450, 900, 1500].map((delay) =>
      window.setTimeout(() => {
        if (!initialFitPendingRef.current || userInteractedRef.current) return;
        fitViewRef.current();
      }, delay)
    );
    return () => timers.forEach((timer) => window.clearTimeout(timer));
  }, [nodes.length]);

  useEffect(() => {
    if (nodes.length === 0 || !initialFitPendingRef.current) return;
    if (viewport.width <= 0 || viewport.height <= 0) return;
    const timer = window.setTimeout(() => {
      if (!initialFitPendingRef.current || userInteractedRef.current) return;
      fitViewRef.current();
    }, 80);
    return () => window.clearTimeout(timer);
  }, [nodes.length, viewport.height, viewport.width]);

  useEffect(() => {
    const element = containerRef.current;
    if (!element) return;
    const handleWheel = (event: WheelEvent) => {
      // Keep the browser/OS from scrolling or zooming the page: this wheel is
      // a graph zoom gesture whenever the pointer is over the canvas.
      markUserInteraction();
      setContextMenu(null);
      event.preventDefault();
      event.stopPropagation();
      const rect = element.getBoundingClientRect();
      const pointerX = event.clientX - rect.left;
      const pointerY = event.clientY - rect.top;
      const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12;
      zoomAt(pointerX, pointerY, factor);
    };
    element.addEventListener("wheel", handleWheel, { passive: false });
    return () => element.removeEventListener("wheel", handleWheel);
  }, [markUserInteraction, zoomAt]);

  const handleKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLDivElement>) => {
      markUserInteraction();
      if (event.key === "Escape" && contextMenu) {
        event.preventDefault();
        setContextMenu(null);
        return;
      }
      const centerX = viewport.width / 2;
      const centerY = viewport.height / 2;
      if (event.key === "+" || event.key === "=") {
        event.preventDefault();
        zoomAt(centerX, centerY, 1.2);
        return;
      }
      if (event.key === "-" || event.key === "_") {
        event.preventDefault();
        zoomAt(centerX, centerY, 1 / 1.2);
        return;
      }
      if (event.key === "0") {
        event.preventDefault();
        fitView();
        return;
      }
      const panStep = 60;
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        setView((current) => ({ ...current, tx: current.tx + panStep }));
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        setView((current) => ({ ...current, tx: current.tx - panStep }));
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        setView((current) => ({ ...current, ty: current.ty + panStep }));
      } else if (event.key === "ArrowDown") {
        event.preventDefault();
        setView((current) => ({ ...current, ty: current.ty - panStep }));
      }
    },
    [
      contextMenu,
      fitView,
      markUserInteraction,
      viewport.height,
      viewport.width,
      zoomAt,
    ]
  );

  const handleBackgroundPointerDown = useCallback(
    (event: React.PointerEvent<SVGRectElement>) => {
      // Clicking the canvas must focus it so +/-/0/arrow shortcuts work.
      markUserInteraction();
      containerRef.current?.focus();
      event.currentTarget.setPointerCapture?.(event.pointerId);
      dragRef.current = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        tx: view.tx,
        ty: view.ty,
      };
    },
    [markUserInteraction, view.tx, view.ty]
  );

  const handleBackgroundPointerMove = useCallback(
    (event: React.PointerEvent<SVGRectElement>) => {
      const drag = dragRef.current;
      if (!drag || drag.pointerId !== event.pointerId) return;
      setView((current) => ({
        ...current,
        tx: drag.tx + (event.clientX - drag.startX),
        ty: drag.ty + (event.clientY - drag.startY),
      }));
    },
    []
  );

  const handleBackgroundPointerUp = useCallback(
    (event: React.PointerEvent<SVGRectElement>) => {
      if (dragRef.current?.pointerId === event.pointerId) {
        dragRef.current = null;
      }
    },
    []
  );

  const selectedId = selection?.id ?? null;
  const showEdgeLabels = edges.length <= 35;
  // Level-of-detail: at a wide fit the labels would collide, so keep them for
  // selected/high-degree nodes until the user zooms in.
  const showAllNodeLabels = view.scale >= 0.75;

  // Greedy label collision filter: circles are separated by the layout, but
  // long Chinese labels can still collide. Keep the highest-degree labels
  // first and drop a label when its estimated box overlaps one already kept.
  const visibleNodeLabels = useMemo(() => {
    const kept: Array<{ x1: number; y1: number; x2: number; y2: number }> = [];
    const visible = new Set<string>();
    const ordered = [...nodes].sort((first, second) => {
      const radiusDiff =
        (layout.radius[second.id] || 0) - (layout.radius[first.id] || 0);
      return radiusDiff !== 0 ? radiusDiff : first.id.localeCompare(second.id);
    });
    for (const node of ordered) {
      const selected = selection?.kind === "node" && selection.id === node.id;
      const radius = layout.radius[node.id] || 14;
      if (!showAllNodeLabels && !selected && radius < 17) continue;
      const point = layout.positions[node.id];
      if (!point) continue;
      const fontSize = Math.max(9.5, Math.min(13, radius * 0.62));
      const text = shorten(node.name);
      const width = text.length * fontSize * 1.12;
      const height = fontSize + 8;
      const box = {
        x1: point.x - width / 2 - 2,
        x2: point.x + width / 2 + 2,
        y1: point.y + radius + 3,
        y2: point.y + radius + 3 + height,
      };
      const overlaps = kept.some(
        (other) =>
          box.x1 < other.x2 &&
          box.x2 > other.x1 &&
          box.y1 < other.y2 &&
          box.y2 > other.y1
      );
      if (selected || !overlaps) {
        visible.add(node.id);
        kept.push(box);
      }
    }
    return visible;
  }, [layout, nodes, selection, showAllNodeLabels]);

  return (
    <div
      ref={containerRef}
      className="relative h-full w-full touch-none overflow-hidden bg-[#F8FAFD] outline-none"
      tabIndex={0}
      role="application"
      aria-label={labels.canvasLabel}
      onKeyDown={handleKeyDown}
    >
      <svg
        className="h-full w-full select-none"
        width={viewport.width}
        height={viewport.height}
        viewBox={`0 0 ${viewport.width} ${viewport.height}`}
        preserveAspectRatio="xMidYMid meet"
        role="img"
        aria-label={labels.canvasLabel}
      >
        <defs>
          <pattern
            id="aidp-graph-grid"
            patternUnits="userSpaceOnUse"
            width="48"
            height="48"
          >
            <circle cx="1.2" cy="1.2" r="1.2" fill="#DCE3ED" />
          </pattern>
          <marker
            id="aidp-graph-arrow"
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="6"
            markerHeight="6"
            orient="auto-start-reverse"
          >
            <path d="M 0 0 L 10 5 L 0 10 z" fill={EDGE_COLOR} />
          </marker>
          <marker
            id="aidp-graph-arrow-selected"
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="6"
            markerHeight="6"
            orient="auto-start-reverse"
          >
            <path d="M 0 0 L 10 5 L 0 10 z" fill={EDGE_SELECTED_COLOR} />
          </marker>
        </defs>

        {/* The background lives in viewport space; the grid is drawn in world
            space so it visibly pans and zooms with the graph. */}
        <rect
          x={0}
          y={0}
          width={viewport.width}
          height={viewport.height}
          fill="#F8FAFD"
          onPointerDown={handleBackgroundPointerDown}
          onPointerMove={handleBackgroundPointerMove}
          onPointerUp={handleBackgroundPointerUp}
          onPointerCancel={handleBackgroundPointerUp}
          className="cursor-grab active:cursor-grabbing"
        />

        <g transform={`translate(${view.tx} ${view.ty}) scale(${view.scale})`}>
          <rect
            x={0}
            y={0}
            width={layout.width}
            height={layout.height}
            fill="url(#aidp-graph-grid)"
            pointerEvents="none"
          />

          {edges.map((edge) => {
            const source = layout.positions[edge.source];
            const target = layout.positions[edge.target];
            if (!source || !target) return null;
            const selected =
              selection?.kind === "edge" && selection.id === edge.id;
            const touchesSelection =
              selection?.kind === "node" &&
              (edge.source === selectedId || edge.target === selectedId);
            const stroke = selected
              ? EDGE_SELECTED_COLOR
              : touchesSelection
                ? "#475569"
                : EDGE_COLOR;
            const dx = target.x - source.x;
            const dy = target.y - source.y;
            const distance = Math.max(0.01, Math.sqrt(dx * dx + dy * dy));
            const sourceRadius = layout.radius[edge.source] || 14;
            const targetRadius = layout.radius[edge.target] || 14;
            const x1 = source.x + (dx / distance) * (sourceRadius + 2);
            const y1 = source.y + (dy / distance) * (sourceRadius + 2);
            const x2 = target.x - (dx / distance) * (targetRadius + 4);
            const y2 = target.y - (dy / distance) * (targetRadius + 4);
            const midX = (x1 + x2) / 2;
            const midY = (y1 + y2) / 2;
            return (
              <g key={edge.id}>
                <line
                  x1={x1}
                  y1={y1}
                  x2={x2}
                  y2={y2}
                  stroke="transparent"
                  strokeWidth={16}
                  className="cursor-pointer"
                  onClick={(event) => {
                    event.stopPropagation();
                    onSelectEdge(edge);
                  }}
                />
                <line
                  x1={x1}
                  y1={y1}
                  x2={x2}
                  y2={y2}
                  stroke={stroke}
                  strokeWidth={selected ? 2.6 : 1.3}
                  markerEnd={
                    selected
                      ? "url(#aidp-graph-arrow-selected)"
                      : "url(#aidp-graph-arrow)"
                  }
                  pointerEvents="none"
                />
                {(showEdgeLabels || selected || touchesSelection) && (
                  <text
                    x={midX}
                    y={midY - 4}
                    textAnchor="middle"
                    fontSize={10}
                    fill="#475569"
                    stroke="#F8FAFD"
                    strokeWidth={4}
                    paintOrder="stroke"
                    pointerEvents="none"
                  >
                    {shorten(edge.relation, 12)}
                  </text>
                )}
              </g>
            );
          })}

          {nodes.map((node) => {
            const point = layout.positions[node.id];
            if (!point) return null;
            const selected =
              selection?.kind === "node" && selection.id === node.id;
            const radius = layout.radius[node.id] || 14;
            const fill = nodeColors[node.id] || GRAPH_UNKNOWN_COLOR;
            const isMain = mainNodeIds.includes(node.id);
            const level = nodeLevels[node.id];
            const shape = TYPE_SHAPES[node.type] || "circle";
            return (
              <g
                key={node.id}
                transform={`translate(${point.x} ${point.y})`}
                role="button"
                tabIndex={-1}
                aria-label={`${node.name} (${node.type})`}
                className="cursor-pointer outline-none"
                onClick={(event) => {
                  event.stopPropagation();
                  markUserInteraction();
                  setContextMenu(null);
                  onSelectNode(node);
                }}
                onContextMenu={(event) => {
                  event.preventDefault();
                  event.stopPropagation();
                  markUserInteraction();
                  containerRef.current?.focus();
                  onSelectNode(node);
                  const rect = containerRef.current?.getBoundingClientRect();
                  setContextMenu({
                    node,
                    x: event.clientX - (rect?.left || 0),
                    y: event.clientY - (rect?.top || 0),
                  });
                }}
                onDoubleClick={(event) => {
                  event.stopPropagation();
                  markUserInteraction();
                  onExpandNextLevel(node);
                }}
              >
                {selected && (
                  <circle r={radius + 9} fill="#0067D1" opacity={0.14} />
                )}
                {isMain && (
                  <circle
                    r={radius + 6}
                    fill="none"
                    stroke="#F59E0B"
                    strokeWidth={2.4}
                  />
                )}
                {shape === "diamond" ? (
                  <polygon
                    points={`0,${-radius} ${radius},0 0,${radius} ${-radius},0`}
                    fill={fill}
                    stroke={selected ? "#0067D1" : "#FFFFFF"}
                    strokeWidth={selected ? 3 : 1.8}
                  />
                ) : shape === "square" ? (
                  <rect
                    x={-radius * 0.84}
                    y={-radius * 0.84}
                    width={radius * 1.68}
                    height={radius * 1.68}
                    rx={4}
                    fill={fill}
                    stroke={selected ? "#0067D1" : "#FFFFFF"}
                    strokeWidth={selected ? 3 : 1.8}
                  />
                ) : (
                  <circle
                    r={radius}
                    fill={fill}
                    stroke={selected ? "#0067D1" : "#FFFFFF"}
                    strokeWidth={selected ? 3 : 1.8}
                  />
                )}
                {visibleNodeLabels.has(node.id) && (
                  <text
                    y={radius + 15}
                    textAnchor="middle"
                    fontSize={Math.max(9.5, Math.min(13, radius * 0.62))}
                    fill="#191919"
                    stroke="#F8FAFD"
                    strokeWidth={4}
                    paintOrder="stroke"
                    pointerEvents="none"
                  >
                    {shorten(node.name)}
                  </text>
                )}
                <title>{`${node.name}${level === undefined ? "" : ` · L${level}`}${isMain ? " · 主节点" : ""}`}</title>
              </g>
            );
          })}
        </g>
      </svg>

      <div className="absolute bottom-3 right-3 z-20 flex flex-col items-center gap-1 rounded-lg border border-gray-200 bg-white/95 p-1 shadow-lg backdrop-blur">
        <span className="px-1 text-[10px] tabular-nums text-gray-500">
          {Math.round(view.scale * 100)}%
        </span>
        <Tooltip title={labels.fit} placement="left">
          <Button
            type="text"
            size="small"
            aria-label={labels.fit}
            icon={<CompressOutlined />}
            onClick={fitView}
          />
        </Tooltip>
        <Tooltip
          title={isFullscreen ? labels.exitFullscreen : labels.fullscreen}
          placement="left"
        >
          <Button
            type="text"
            size="small"
            aria-label={
              isFullscreen ? labels.exitFullscreen : labels.fullscreen
            }
            icon={
              isFullscreen ? <FullscreenExitOutlined /> : <FullscreenOutlined />
            }
            onClick={onToggleFullscreen}
          />
        </Tooltip>
        <span className="h-px w-5 bg-gray-200" />
        <Tooltip title={labels.zoomIn} placement="left">
          <Button
            type="text"
            size="small"
            aria-label={labels.zoomIn}
            icon={<ZoomInOutlined />}
            onClick={() => zoomAt(viewport.width / 2, viewport.height / 2, 1.2)}
          />
        </Tooltip>
        <Tooltip title={labels.zoomOut} placement="left">
          <Button
            type="text"
            size="small"
            aria-label={labels.zoomOut}
            icon={<ZoomOutOutlined />}
            onClick={() =>
              zoomAt(viewport.width / 2, viewport.height / 2, 1 / 1.2)
            }
          />
        </Tooltip>
      </div>

      {contextMenu && (
        <div
          ref={menuRef}
          className="absolute z-50 min-w-[176px] rounded-lg border border-gray-200 bg-white p-1 shadow-2xl"
          style={{
            left: Math.min(
              Math.max(8, contextMenu.x),
              Math.max(8, viewport.width - 190)
            ),
            top: Math.min(
              Math.max(8, contextMenu.y),
              Math.max(8, viewport.height - 140)
            ),
          }}
          role="menu"
          aria-label={contextMenu.node.name}
        >
          <button
            type="button"
            role="menuitem"
            className="block w-full rounded px-2 py-1.5 text-left text-xs text-gray-700 hover:bg-gray-100"
            onClick={() => {
              onSelectNode(contextMenu.node);
              setContextMenu(null);
            }}
          >
            {labels.contextViewDetail}
          </button>
          <button
            type="button"
            role="menuitem"
            className="block w-full rounded px-2 py-1.5 text-left text-xs text-gray-700 hover:bg-gray-100"
            onClick={() => {
              onExpandNextLevel(contextMenu.node);
              setContextMenu(null);
            }}
          >
            {labels.contextExpand}
          </button>
          {collapsibleNodeIds.includes(contextMenu.node.id) && (
            <button
              type="button"
              role="menuitem"
              className="block w-full rounded px-2 py-1.5 text-left text-xs text-gray-700 hover:bg-gray-100"
              onClick={() => {
                onCollapseNextLevel(contextMenu.node.id);
                setContextMenu(null);
              }}
            >
              {labels.contextCollapse}
            </button>
          )}
        </div>
      )}
    </div>
  );
};

export default AidpGraphCanvas;
