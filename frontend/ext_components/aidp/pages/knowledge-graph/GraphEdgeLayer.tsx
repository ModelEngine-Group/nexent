// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useLayoutEffect, useRef } from "react";
import { GRAPH_PALETTE, GRAPH_UNKNOWN_COLOR } from "./utils/graphColors";
import type { EdgeRoute } from "./utils/graphScene";

export const edgeColor = (selected: boolean, near: boolean) =>
  selected ? "#0067D1" : near ? GRAPH_PALETTE[0] : GRAPH_UNKNOWN_COLOR;

// A single backing surface for dense diagrams. SVG hit paths, nodes and
// labels above it retain the same keyboard, hover and selection behaviour.
export default function GraphEdgeLayer({
  routes,
  view,
  viewport,
  selected,
  active,
}: {
  routes: EdgeRoute[];
  view: { scale: number; tx: number; ty: number };
  viewport: { width: number; height: number };
  selected?: string;
  active: Set<string> | null;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!ctx || !canvas) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.round(viewport.width * ratio),
      height = Math.round(viewport.height * ratio);
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    ctx.resetTransform();
    ctx.clearRect(0, 0, width, height);
    ctx.setTransform(
      view.scale * ratio,
      0,
      0,
      view.scale * ratio,
      view.tx * ratio,
      view.ty * ratio
    );
    for (const { edge, start, segments } of routes) {
      const highlight = edge.id === selected;
      const near = active?.has(edge.id) ?? false;
      ctx.globalAlpha = active && !near ? 0.16 : 1;
      ctx.strokeStyle = ctx.fillStyle = edgeColor(highlight, near);
      ctx.lineWidth = highlight ? 2.6 : near ? 2 : 1.3;
      ctx.beginPath();
      ctx.moveTo(start.x, start.y);
      for (const { control, end } of segments) {
        ctx.quadraticCurveTo(control.x, control.y, end.x, end.y);
      }
      ctx.stroke();
      const { control, end } = segments[segments.length - 1];
      const theta = Math.atan2(end.y - control.y, end.x - control.x);
      const dx = Math.cos(theta),
        dy = Math.sin(theta);
      // Match the SVG marker's 6-unit box and (8, 5) reference point.
      // Selection changes the stroke without enlarging the arrow into a node.
      const len = 4.8;
      ctx.beginPath();
      ctx.moveTo(end.x + dx * 1.2, end.y + dy * 1.2);
      ctx.lineTo(end.x - len * dx + 3 * dy, end.y - len * dy - 3 * dx);
      ctx.lineTo(end.x - len * dx - 3 * dy, end.y - len * dy + 3 * dx);
      ctx.fill();
    }
  }, [routes, view, viewport, selected, active]);
  return (
    <canvas
      ref={ref}
      aria-hidden
      className="pointer-events-none absolute inset-0 h-full w-full"
    />
  );
}
