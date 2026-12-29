// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { memo, useMemo } from "react";
import { GraphCanvasIcon } from "./GraphNodeIcon";
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";
import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";

import styles from "./GraphMarks.module.css";
import { edgeColor } from "./GraphEdgeLayer";
import { GRAPH_UNKNOWN_COLOR } from "./utils/graphColors";
import type { GraphLayout } from "./utils/graphLayout";
import { LABEL_FONT, placeLabels, type EdgeRoute } from "./utils/graphScene";

interface MarkProps {
  nodes: AidpGraphNode[];
  routes: EdgeRoute[];
  layout: GraphLayout;
  labelScale: number;
  selection: { kind: "edge" | "node"; id: string } | null;
  mainNodeIds: string[];
  matchIds: Set<string>;
  focused: Set<string>;
  active: Set<string> | null;
  nodeColors: Record<string, string>;
  dense: boolean;
  showRelations: boolean;
  dimOthers: boolean;
}

function GraphMarks({
  nodes,
  routes,
  layout,
  labelScale,
  selection,
  mainNodeIds,
  matchIds,
  focused,
  active,
  nodeColors,
  dense,
  showRelations,
  dimOthers,
}: MarkProps) {
  const relations = useGraphRelationNames();
  const gradient = React.useId();
  const main = useMemo(() => new Set(mainNodeIds), [mainNodeIds]);
  // Pointer feedback must not move the labels under the pointer or remeasure
  // every name on each hover. Only a committed selection affects placement.
  const { priorityIds, flowEdges } = useMemo(() => {
    const ids = new Set<string>();
    const flowEdges = new Set<string>();
    if (!selection) return { priorityIds: ids, flowEdges };
    if (selection.kind === "node") ids.add(selection.id);
    for (const { edge } of routes) {
      if (
        selection.kind === "edge"
          ? edge.id === selection.id
          : edge.source === selection.id || edge.target === selection.id
      ) {
        // Keep the same paths mounted across hover and legend changes.
        if (flowEdges.size < 18) flowEdges.add(edge.id);
        ids.add(edge.source);
        ids.add(edge.target);
      }
    }
    return { priorityIds: ids, flowEdges };
  }, [selection, routes]);
  const labels = useMemo(
    () =>
      placeLabels(
        nodes,
        routes,
        layout,
        labelScale,
        selection,
        main,
        matchIds,
        priorityIds,
        relations.label,
        showRelations
      ),
    [
      nodes,
      routes,
      layout,
      labelScale,
      selection,
      main,
      matchIds,
      priorityIds,
      relations,
      showRelations,
    ]
  );
  const text = new Map(labels.map((l) => [l.kind + ":" + l.id, l]));
  const renderText = (
    item: AidpGraphNode | AidpGraphEdge,
    kind: "node" | "edge",
    x = 0,
    y = 0
  ) => {
    const label = text.get(kind + ":" + item.id);
    if (!label) return null;
    const important = active?.has(item.id);
    const tagged = kind === "edge" && !dense;
    const pad = 4 / labelScale;
    return (
      <>
        {tagged && (
          <rect
            x={label.x - label.width / 2 - pad}
            y={label.y - label.size * 0.74}
            width={label.width + 2 * pad}
            height={label.size * 1.48}
            rx={pad}
            fill="white"
            stroke={
              important ? "var(--color-info-subtle)" : "var(--color-border)"
            }
            strokeWidth={1 / labelScale}
          />
        )}
        <text
          x={label.x - x}
          y={label.y - y}
          textAnchor="middle"
          dominantBaseline="central"
          fontFamily={LABEL_FONT}
          fontSize={label.size}
          fontWeight={kind === "node" && selection?.id === item.id ? 600 : 400}
          fill={
            important || selection?.id === item.id
              ? "var(--color-brand)"
              : kind === "node"
                ? "#17263d"
                : "#43546a"
          }
          stroke={tagged ? "none" : "white"}
          strokeWidth={3 / labelScale}
          strokeLinejoin="round"
          paintOrder="stroke"
        >
          {label.text}
        </text>
      </>
    );
  };
  return (
    <>
      <defs>
        <linearGradient id={gradient} x1="0" y1="0" x2="0.45" y2="1">
          <stop stopColor="white" stopOpacity={0.34} />
          <stop offset="0.78" stopColor="white" stopOpacity={0} />
        </linearGradient>
      </defs>
      {routes.map(({ edge, path }) => {
        const selected = selection?.kind === "edge" && selection.id === edge.id;
        const full = relations.full(edge.relation);
        const near = active?.has(edge.id) ?? false;
        const flowing = flowEdges.has(edge.id);
        const highlighted = near || flowing;
        return (
          <g
            key={"edge:" + edge.id}
            data-edge={edge.id}
            data-graph-name={full}
            className={styles.mark}
            role="button"
            aria-label={full}
            opacity={active && !near ? (dimOthers ? 0.15 : 0.6) : 1}
          >
            <path
              d={path}
              fill="none"
              stroke="transparent"
              strokeWidth={dense ? 7 : 12}
              vectorEffect="non-scaling-stroke"
            />
            {!dense && (
              <path
                d={path}
                fill="none"
                stroke={edgeColor(selected, highlighted)}
                strokeWidth={
                  (selected ? 2.6 : highlighted ? 2.1 : 1.3) /
                  Math.max(1, labelScale)
                }
                pointerEvents="none"
                markerEnd={
                  selected || highlighted
                    ? "url(#aidp-graph-arrow-selected)"
                    : "url(#aidp-graph-arrow)"
                }
              />
            )}
            {flowing && (
              <path
                className={styles.flow}
                pointerEvents="none"
                d={path}
                fill="none"
                strokeWidth={3 / Math.max(1, labelScale)}
                pathLength={101}
                strokeDasharray="1 100"
                strokeLinecap="round"
              />
            )}
          </g>
        );
      })}
      {showRelations &&
        routes.map(({ edge }) => {
          if (!text.has("edge:" + edge.id)) return null;
          return (
            <g
              key={"label:" + edge.id}
              data-edge-label={edge.id}
              data-graph-name={relations.full(edge.relation)}
              className={styles.mark}
              opacity={
                active && !active.has(edge.id) ? (dimOthers ? 0.15 : 0.75) : 1
              }
            >
              {renderText(edge, "edge")}
            </g>
          );
        })}
      {nodes.map((node) => {
        const p = layout.positions[node.id];
        if (!p) return null;
        const selected = selection?.kind === "node" && selection.id === node.id;
        const r = layout.radius[node.id] || 14;
        const label = text.get("node:" + node.id);
        const color = nodeColors[node.id] || GRAPH_UNKNOWN_COLOR;
        const accent = main.has(node.id) || matchIds.has(node.id);
        return (
          <g
            key={"node:" + node.id}
            data-node={node.id}
            data-graph-name={node.name}
            transform={`translate(${p.x} ${p.y})`}
            role="button"
            tabIndex={-1}
            aria-label={`${node.name} (${node.type})`}
            className={styles.mark}
            opacity={
              dimOthers && focused.size && !focused.has(node.id) ? 0.22 : 1
            }
          >
            {label?.leader && (
              <line
                x2={label.x - p.x}
                y2={label.y - p.y}
                stroke="#326BB8"
                strokeWidth={1.2 / labelScale}
                strokeDasharray={`${3 / labelScale} ${2 / labelScale}`}
                pointerEvents="none"
              />
            )}
            {selected && <circle r={r + 6} fill={color} opacity={0.16} />}
            {selected && (
              <circle r={r + 2.4} fill="white" stroke={color} strokeWidth={2} />
            )}
            <circle
              r={r}
              fill={color}
              stroke={accent && !selected ? "var(--color-brand)" : "white"}
              strokeWidth={1.6}
            />
            {!dense && (
              <circle r={r} fill={`url(#${gradient})`} pointerEvents="none" />
            )}
            {selected && <GraphCanvasIcon type={node.type} radius={r} />}
            {renderText(node, "node", p.x, p.y)}
          </g>
        );
      })}
    </>
  );
}

export default memo(GraphMarks);
