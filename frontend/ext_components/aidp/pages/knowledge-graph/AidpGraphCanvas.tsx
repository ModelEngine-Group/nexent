// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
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

import GraphEdgeLayer, { edgeColor } from "./GraphEdgeLayer";
import GraphMarks from "./GraphMarks";
import { useGraphRoutes } from "./hooks/useGraphRoutes";
import type { GraphLayout } from "./utils/graphLayout";

const MIN_SCALE = 0.04;
const MAX_SCALE = 4;
const FIT_PADDING = 32;
const TOOLBAR_WIDTH = 48;

const EDGE_COLOR = edgeColor(false, false);
const EDGE_SELECTED_COLOR = edgeColor(true, false);

export interface AidpGraphSelection {
  reveal?: boolean;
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
  onExpandNextLevel?: (node: AidpGraphNode) => void;
  onCollapseNextLevel?: (nodeId: string) => void;
  /** Nodes that currently have a deeper visible neighbour to collapse. */
  collapsibleNodeIds: string[];
  /** Level-0 anchor nodes. */
  mainNodeIds: string[];
  matchIds: Set<string>;
  showRelations: boolean;
  highlightedIds?: Set<string>;
  isFullscreen: boolean;
  onToggleFullscreen: () => void;
  /** Viewport space covered by floating panels/toolbars, in CSS pixels. */
  insets: { left: number; right: number; top: number; bottom: number };
  /** Increment to request a refit after a scene or fullscreen change. */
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
  matchIds,
  showRelations,
  highlightedIds,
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
  const [hoverId, setHoverId] = useState<string | null>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const hoverTimer = useRef<number | undefined>(undefined);
  const hoverMark = useRef<SVGGElement | null>(null);
  const clearTip = useCallback(() => {
    window.clearTimeout(hoverTimer.current);
    hoverMark.current = null;
    if (tipRef.current && !tipRef.current.hidden) tipRef.current.hidden = true;
  }, []);
  const hideTip = useCallback(() => {
    clearTip();
    setHoverId(null);
  }, [clearTip]);
  const fittedRef = useRef(false);
  const dragFrame = useRef<number | null>(null);
  useEffect(
    () => () => {
      if (dragFrame.current !== null) cancelAnimationFrame(dragFrame.current);
    },
    []
  );

  const markUserInteraction = useCallback(() => {
    hideTip();
    fittedRef.current = true;
  }, [hideTip]);
  const lastFitSignalRef = useRef(fitSignal);
  const revealed = useRef<AidpGraphSelection | null>(null);
  // Preserve zoom and the user's camera while following links in the detail
  // panel. Pan only if the new selection would be outside the visible area.
  useEffect(() => {
    if (
      !selection?.reveal ||
      selection.kind !== "node" ||
      revealed.current === selection
    )
      return;
    const point = layout.positions[selection.id];
    if (!point || !viewport.width || !viewport.height) return;
    const frame = requestAnimationFrame(() => {
      revealed.current = selection;
      const left = insets.left,
        right = viewport.width - insets.right;
      const top = insets.top,
        bottom = viewport.height - insets.bottom;
      setView((current) => {
        const x = point.x * current.scale + current.tx;
        const y = point.y * current.scale + current.ty;
        const pad = (layout.radius[selection.id] || 14) * current.scale + 8;
        if (
          x >= left + pad &&
          x <= right - pad &&
          y >= top + pad &&
          y <= bottom - pad
        )
          return current;
        return {
          ...current,
          tx: current.tx + (left + right) / 2 - x,
          ty: current.ty + (top + bottom) / 2 - y,
        };
      });
    });
    return () => cancelAnimationFrame(frame);
  }, [selection, layout.positions, layout.radius, insets, viewport]);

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

  // Keep the visible center when the toolbar wraps or the inspector moves
  // below the graph on resize. Opening a panel alone must not pan the graph.
  const lastViewport = useRef({ viewport, insets });
  useLayoutEffect(() => {
    const previous = lastViewport.current;
    lastViewport.current = { viewport, insets };
    if (
      !fittedRef.current ||
      !previous.viewport.width ||
      (previous.viewport.width === viewport.width &&
        previous.viewport.height === viewport.height)
    )
      return;
    const center = ({ viewport: size, insets: pad }: typeof previous) => ({
      x: (size.width + pad.left - pad.right) / 2,
      y: (size.height + pad.top - pad.bottom) / 2,
    });
    const from = center(previous);
    const to = center(lastViewport.current);
    setView((current) => ({
      ...current,
      tx: current.tx + (to.x - from.x),
      ty: current.ty + (to.y - from.y),
    }));
  }, [viewport, insets]);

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

  const { routes, pending } = useGraphRoutes(nodes, edges, layout);
  const fitScene = useCallback(
    (automatic: boolean) => {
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
      // Include bends and loops outside the node bounds when fitting a scene.
      for (const { start, segments } of routes) {
        let p = start;
        for (const { control, end } of segments) {
          const x = (p.x + 2 * control.x + end.x) / 4,
            y = (p.y + 2 * control.y + end.y) / 4;
          minX = Math.min(minX, x, p.x, end.x);
          maxX = Math.max(maxX, x, p.x, end.x);
          minY = Math.min(minY, y, p.y, end.y);
          maxY = Math.max(maxY, y, p.y, end.y);
          p = end;
        }
      }
      const contentWidth = Math.max(1, maxX - minX);
      const contentHeight = Math.max(1, maxY - minY);
      const rightInset = Math.max(TOOLBAR_WIDTH, insets.right);
      // A long label can extend past the node radius at either side.
      const horizontalPadding = Math.max(
        FIT_PADDING,
        56 - Math.min(insets.left, rightInset)
      );
      const availableWidth = Math.max(
        120,
        viewport.width - insets.left - rightInset - horizontalPadding * 2
      );
      const availableHeight = Math.max(
        120,
        viewport.height - insets.top - insets.bottom - FIT_PADDING * 2
      );
      let scale = clampScale(
        Math.min(availableWidth / contentWidth, availableHeight / contentHeight)
      );
      let centerX = (minX + maxX) / 2;
      let centerY = (minY + maxY) / 2;
      // On entry, don't shrink a dominant or explicitly requested component
      // to fit remote islands. The Fit button and 0 always reveal everything.
      if (automatic && layout.primaryIds?.length) {
        let left = Infinity,
          right = -Infinity,
          top = Infinity,
          bottom = -Infinity;
        for (const id of layout.primaryIds) {
          const p = layout.positions[id];
          if (!p) continue;
          const r = layout.radius[id] + 20;
          left = Math.min(left, p.x - r);
          right = Math.max(right, p.x + r);
          top = Math.min(top, p.y - r);
          bottom = Math.max(bottom, p.y + r);
        }
        const mainScale = Math.min(
          availableWidth / (right - left),
          availableHeight / (bottom - top),
          0.85
        );
        if (mainScale > scale) {
          scale = mainScale;
          centerX = (left + right) / 2;
          centerY = (top + bottom) / 2;
        }
      }
      const viewCenterX =
        insets.left + (viewport.width - insets.left - rightInset) / 2;
      const viewCenterY =
        insets.top + (viewport.height - insets.top - insets.bottom) / 2;
      if (automatic) scale = Math.min(scale, 1.85);
      setView({
        scale,
        tx: viewCenterX - centerX * scale,
        ty: viewCenterY - centerY * scale,
      });
    },
    [
      clampScale,
      insets.bottom,
      insets.left,
      insets.right,
      insets.top,
      layout.positions,
      layout.radius,
      layout.primaryIds,
      nodes,
      routes,
      viewport,
    ]
  );
  const fitView = useCallback(() => fitScene(false), [fitScene]);

  useEffect(() => {
    if (!nodes.length) {
      fittedRef.current = false;
      return;
    }
    if (!viewport.width || !viewport.height || pending) return;
    // Keep the camera stable on expand, collapse and panel changes.
    if (fittedRef.current && lastFitSignalRef.current === fitSignal) return;
    const frame = requestAnimationFrame(() => {
      if (fittedRef.current && lastFitSignalRef.current === fitSignal) return;
      lastFitSignalRef.current = fitSignal;
      fittedRef.current = true;
      fitScene(true);
    });
    return () => cancelAnimationFrame(frame);
  }, [
    fitSignal,
    fitScene,
    nodes.length,
    pending,
    viewport.height,
    viewport.width,
  ]);

  useEffect(() => {
    const element = containerRef.current;
    if (!element) return;
    let frame: number | null = null;
    let factor = 1,
      x = 0,
      y = 0;
    const handleWheel = (event: WheelEvent) => {
      // Keep the browser/OS from scrolling or zooming the page: this wheel is
      // a graph zoom gesture whenever the pointer is over the canvas.
      markUserInteraction();
      setContextMenu(null);
      event.preventDefault();
      event.stopPropagation();
      x = event.clientX;
      y = event.clientY;
      factor *= event.deltaY < 0 ? 1.12 : 1 / 1.12;
      if (frame !== null) return;
      frame = requestAnimationFrame(() => {
        const rect = element.getBoundingClientRect();
        zoomAt(x - rect.left, y - rect.top, factor);
        frame = null;
        factor = 1;
      });
    };
    element.addEventListener("wheel", handleWheel, { passive: false });
    return () => {
      element.removeEventListener("wheel", handleWheel);
      if (frame !== null) cancelAnimationFrame(frame);
    };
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
      containerRef.current?.focus({ preventScroll: true });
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
      const tx = drag.tx + event.clientX - drag.startX;
      const ty = drag.ty + event.clientY - drag.startY;
      if (dragFrame.current !== null) cancelAnimationFrame(dragFrame.current);
      dragFrame.current = requestAnimationFrame(() => {
        dragFrame.current = null;
        setView((current) => ({ ...current, tx, ty }));
      });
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

  const [labelScale, setLabelScale] = useState(1);
  useEffect(() => {
    // Labels move with the scene while zooming. Repack when the gesture settles.
    const timer = window.setTimeout(() => setLabelScale(view.scale), 85);
    return () => window.clearTimeout(timer);
  }, [view.scale]);
  const byNode = useMemo(
    () => new Map(nodes.map((node) => [node.id, node])),
    [nodes]
  );
  const byEdge = useMemo(
    () => new Map(edges.map((edge) => [edge.id, edge])),
    [edges]
  );
  const { focused, active } = useMemo(() => {
    if (highlightedIds && !hoverId) {
      return {
        focused: highlightedIds,
        active: new Set(
          edges
            .filter(
              (e) =>
                highlightedIds.has(e.source) || highlightedIds.has(e.target)
            )
            .map((e) => e.id)
        ),
      };
    }
    const target = hoverId ? { kind: "node", id: hoverId } : selection;
    const focused = new Set<string>();
    if (!target || !(target.kind === "node" ? byNode : byEdge).has(target.id))
      return { focused, active: null };
    const active = new Set<string>();
    if (target.kind === "node") focused.add(target.id);
    for (const edge of edges) {
      if (
        target.kind === "edge"
          ? target.id === edge.id
          : target.id === edge.source || target.id === edge.target
      ) {
        active.add(edge.id);
        focused.add(edge.source);
        focused.add(edge.target);
      }
    }
    return { focused, active };
  }, [edges, selection, hoverId, highlightedIds, byNode, byEdge]);
  const dense = routes.length >= 500 || nodes.length >= 400;
  const targetMark = (event: React.MouseEvent<SVGSVGElement>) =>
    (event.target as Element).closest<SVGGElement>("[data-graph-name]");
  const showTip = (event: React.PointerEvent<SVGSVGElement>) => {
    const mark = targetMark(event);
    if (event.pointerType === "touch" || dragRef.current || contextMenu) return;
    if (mark === hoverMark.current) return;
    clearTip();
    hoverMark.current = mark;
    const { clientX, clientY, currentTarget } = event;
    // Crossing a label or the narrow gap between a node and its name
    // should not flash the whole graph. Wait for a deliberate hover.
    hoverTimer.current = window.setTimeout(
      () => {
        setHoverId(mark?.dataset.node ?? null);
        const tip = tipRef.current;
        if (!tip || !mark || !mark.isConnected) return;
        tip.textContent = mark.dataset.graphName || "";
        tip.hidden = false;
        const rect = currentTarget.getBoundingClientRect();
        const x = clientX - rect.left,
          y = clientY - rect.top;
        tip.style.left =
          Math.max(4, Math.min(x + 12, rect.width - tip.offsetWidth - 4)) +
          "px";
        tip.style.top =
          Math.max(
            4,
            y + tip.offsetHeight + 20 > rect.height
              ? y - tip.offsetHeight - 12
              : y + 14
          ) + "px";
      },
      mark ? 150 : 75
    );
  };
  useEffect(() => {
    return hideTip;
  }, [nodes, edges, hideTip, view]);

  return (
    <div
      ref={containerRef}
      className="relative h-full w-full touch-none overflow-hidden bg-white outline-none"
      tabIndex={0}
      role="application"
      aria-label={labels.canvasLabel}
      onKeyDown={handleKeyDown}
    >
      {dense && (
        <GraphEdgeLayer
          routes={routes}
          selected={selection?.kind === "edge" ? selection.id : undefined}
          active={active}
          view={view}
          viewport={viewport}
        />
      )}
      <svg
        data-density={dense ? "dense" : undefined}
        className="relative h-full w-full select-none"
        onPointerOver={showTip}
        onPointerLeave={hideTip}
        onClick={(event) => {
          const mark = targetMark(event);
          if (!mark) return;
          markUserInteraction();
          setContextMenu(null);
          const node = byNode.get(mark.dataset.node || "");
          const edge = byEdge.get(
            mark.dataset.edge || mark.dataset.edgeLabel || ""
          );
          if (node) onSelectNode(node);
          if (edge) onSelectEdge(edge);
        }}
        onDoubleClick={(event) => {
          const node = byNode.get(targetMark(event)?.dataset.node || "");
          if (node) onExpandNextLevel?.(node);
        }}
        onContextMenu={(event) => {
          const node = byNode.get(targetMark(event)?.dataset.node || "");
          if (!node || !onExpandNextLevel) return;
          event.preventDefault();
          markUserInteraction();
          containerRef.current?.focus({ preventScroll: true });
          onSelectNode(node);
          const rect = event.currentTarget.getBoundingClientRect();
          setContextMenu({
            node,
            x: event.clientX - rect.left,
            y: event.clientY - rect.top,
          });
        }}
        width={viewport.width}
        height={viewport.height}
        viewBox={`0 0 ${viewport.width} ${viewport.height}`}
        preserveAspectRatio="xMidYMid meet"
        role="img"
        aria-label={labels.canvasLabel}
      >
        <defs>
          <marker
            id="aidp-graph-arrow"
            markerUnits="userSpaceOnUse"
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
            markerUnits="userSpaceOnUse"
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

        <rect
          x={0}
          y={0}
          width={viewport.width}
          height={viewport.height}
          fill="transparent"
          onPointerDown={handleBackgroundPointerDown}
          onPointerMove={handleBackgroundPointerMove}
          onPointerUp={handleBackgroundPointerUp}
          onPointerCancel={handleBackgroundPointerUp}
          className="cursor-grab active:cursor-grabbing"
        />

        <g transform={`translate(${view.tx} ${view.ty}) scale(${view.scale})`}>
          <GraphMarks
            nodes={nodes}
            routes={routes}
            layout={layout}
            labelScale={labelScale}
            selection={selection}
            mainNodeIds={mainNodeIds}
            matchIds={matchIds}
            focused={focused}
            active={active}
            nodeColors={nodeColors}
            dense={dense}
            showRelations={showRelations}
            dimOthers={!!hoverId || !!highlightedIds}
          />
        </g>
      </svg>
      <div
        ref={tipRef}
        hidden
        role="tooltip"
        className="pointer-events-none absolute z-40 max-w-[min(400px,90%)] whitespace-pre-wrap break-words rounded-md bg-slate-900/95 px-3 py-2 text-xs leading-5 text-white shadow-lg"
        style={{ overflowWrap: "anywhere" }}
      />

      <div className="absolute bottom-3 right-3 z-20 flex items-center gap-1 rounded-lg border border-gray-200 bg-white/95 p-1 shadow-lg backdrop-blur">
        <span className="px-1 text-[10px] tabular-nums text-gray-500">
          {Math.round(view.scale * 100)}%
        </span>
        <Tooltip title={labels.fit} placement="top">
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
          placement="top"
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
        <span className="h-5 w-px bg-gray-200" />
        <Tooltip title={labels.zoomIn} placement="top">
          <Button
            type="text"
            size="small"
            aria-label={labels.zoomIn}
            icon={<ZoomInOutlined />}
            onClick={() => zoomAt(viewport.width / 2, viewport.height / 2, 1.2)}
          />
        </Tooltip>
        <Tooltip title={labels.zoomOut} placement="top">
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
              onExpandNextLevel?.(contextMenu.node);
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
                onCollapseNextLevel?.(contextMenu.node.id);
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
