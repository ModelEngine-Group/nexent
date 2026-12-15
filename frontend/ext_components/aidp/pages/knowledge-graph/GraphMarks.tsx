// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { memo, useMemo } from "react";
import { useTranslation } from "react-i18next";
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";
import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";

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
  groups: Map<string, string[]>;
  focused: Set<string>;
  active: Set<string> | null;
  nodeColors: Record<string, string>;
  dense: boolean;
}

function GraphMarks({
  nodes,
  routes,
  layout,
  labelScale,
  selection,
  mainNodeIds,
  matchIds,
  groups,
  focused,
  active,
  nodeColors,
  dense,
}: MarkProps) {
  const { t } = useTranslation();
  const relations = useGraphRelationNames();
  const main = useMemo(() => new Set(mainNodeIds), [mainNodeIds]);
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
        focused,
        groups.size > 0,
        relations.label
      ),
    [
      nodes,
      routes,
      layout,
      labelScale,
      selection,
      main,
      matchIds,
      focused,
      groups.size,
      relations,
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
    return (
      <text
        x={label.x - x}
        y={label.y - y}
        textAnchor="middle"
        dominantBaseline="central"
        fontFamily={LABEL_FONT}
        fontSize={label.size}
        fill={kind === "node" ? "#17263d" : "#43546a"}
        stroke="#F8FAFD"
        strokeWidth={3 / labelScale}
        strokeLinejoin="round"
        paintOrder="stroke"
      >
        {label.text}
      </text>
    );
  };
  return (
    <>
      {routes.map(({ edge, path }) => {
        const selected = selection?.kind === "edge" && selection.id === edge.id;
        const full = relations.full(edge.relation);
        const near = active?.has(edge.id) ?? false;
        return (
          <g
            key={"edge:" + edge.id}
            data-edge={edge.id}
            data-graph-name={full}
            className="cursor-pointer"
            role="button"
            aria-label={full}
            opacity={active && !near ? 0.18 : 1}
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
                stroke={edgeColor(selected, near)}
                strokeWidth={selected ? 2.6 : 1.3}
                pointerEvents="none"
                markerEnd={
                  selected
                    ? "url(#aidp-graph-arrow-selected)"
                    : "url(#aidp-graph-arrow)"
                }
              />
            )}
            {renderText(edge, "edge")}
          </g>
        );
      })}
      {nodes.map((node) => {
        const p = layout.positions[node.id];
        if (!p) return null;
        const selected = selection?.kind === "node" && selection.id === node.id;
        const r = layout.radius[node.id] || 14;
        const count = groups.get(node.id)?.length;
        const label = text.get("node:" + node.id);
        const full = count
          ? t("aidpKnowledge.graphGroupLabel", { name: node.name, count })
          : node.name;
        const accent = main.has(node.id) || matchIds.has(node.id);
        return (
          <g
            key={(count ? "group:" : "node:") + node.id}
            data-node={node.id}
            data-graph-name={full}
            transform={`translate(${p.x} ${p.y})`}
            role="button"
            tabIndex={-1}
            aria-label={count ? full : `${node.name} (${node.type})`}
            className="cursor-pointer outline-none"
            opacity={focused.size && !focused.has(node.id) ? 0.26 : 1}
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
            {selected && <circle r={r + 7} fill="#0067D1" opacity={0.14} />}
            <circle
              r={r}
              fill={
                count ? "#2368B5" : nodeColors[node.id] || GRAPH_UNKNOWN_COLOR
              }
              stroke={selected ? "#0067D1" : accent ? "#326BB8" : "white"}
              strokeWidth={selected ? 3 : 1.8}
            />
            {count && (
              <text
                textAnchor="middle"
                dominantBaseline="central"
                fontSize={Math.min(r, Math.max(13, 11 / labelScale))}
                fontWeight={600}
                fill="#fff"
              >
                {count}
              </text>
            )}
            {renderText(node, "node", p.x, p.y)}
          </g>
        );
      })}
    </>
  );
}

export default memo(GraphMarks);
