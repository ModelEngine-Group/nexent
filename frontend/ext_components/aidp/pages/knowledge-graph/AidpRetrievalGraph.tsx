// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useMemo, useState } from "react";
import { Modal, Spin } from "antd";
import { useTranslation } from "react-i18next";

import log from "@/lib/logger";
import AidpGraphCanvas, { type AidpGraphSelection } from "./AidpGraphCanvas";
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";
import { graphNodeColor } from "./utils/graphColors";
import {
  layoutGraph,
  type GraphLayout,
  type LayoutInput,
} from "./utils/graphLayout";
import type { RetrievalTrace } from "./utils/traceGraph";

const insets = { top: 0, right: 0, bottom: 36, left: 0 };

function useTraceLayout({ nodes, edges }: RetrievalTrace) {
  const [layout, setLayout] = useState<GraphLayout>();
  useEffect(() => {
    const fallback = () => setLayout(layoutGraph(nodes, edges));
    if (nodes.length < 100 || typeof Worker === "undefined") {
      fallback();
      return;
    }
    let worker: Worker | undefined;
    const onFailure = (error: unknown) => {
      worker?.terminate();
      log.warn("AIDP graph layout worker failed", {
        nodes: nodes.length,
        edges: edges.length,
        reason: error instanceof Error ? error.name : "worker error",
      });
      fallback();
    };
    try {
      worker = new Worker(
        new URL("./utils/graphLayout.worker.ts", import.meta.url),
        { type: "module" }
      );
      worker.onmessage = ({ data }: MessageEvent<GraphLayout>) => {
        worker?.terminate();
        setLayout(data);
      };
      worker.onerror = worker.onmessageerror = onFailure;
      worker.postMessage({
        previous: null,
        nodes: nodes.map(({ id }) => ({ id })),
        edges: edges.map(({ source, target }) => ({ source, target })),
      } satisfies LayoutInput);
    } catch (error) {
      onFailure(error);
    }
    return () => worker?.terminate();
  }, [nodes, edges]);
  return layout;
}

export default function AidpRetrievalGraph({
  trace,
}: {
  trace: RetrievalTrace;
}) {
  const { t } = useTranslation();
  const relations = useGraphRelationNames();
  const [fullscreen, setFullscreen] = useState(false);
  const [selection, select] = useState<AidpGraphSelection | null>(null);
  const layout = useTraceLayout(trace);
  const { nodes, edges } = trace;
  const colors = useMemo(
    () =>
      Object.fromEntries(
        nodes.map((node) => [node.id, graphNodeColor(node.type)])
      ),
    [nodes]
  );
  const byId = useMemo(
    () => new Map(nodes.map((node) => [node.id, node])),
    [nodes]
  );
  const typeLabels = new Map([
    ["entity", t("aidpKnowledge.graphNodeEntity")],
    ["chunk", t("aidpKnowledge.graphNodeChunk")],
    ["event", t("aidpKnowledge.graphNodeEvent")],
  ]);
  const node = selection?.kind === "node" ? byId.get(selection.id) : undefined;
  const edge =
    selection?.kind === "edge"
      ? edges.find((item) => item.id === selection.id)
      : undefined;
  const value = node?.properties.score ?? edge?.properties.weight;
  const detail = node
    ? [typeLabels.get(node.type) ?? node.type, node.name].join(" · ")
    : edge
      ? [
          byId.get(edge.source)?.name,
          relations.full(edge.relation),
          byId.get(edge.target)?.name,
        ].join(" → ")
      : "";
  const title = t("chat.sources.traceGraph");
  if (!layout) return <Spin className="block py-6" />;
  const view = (
    <div className="overflow-hidden rounded-lg border border-slate-200">
      <div
        className={
          fullscreen ? "h-[calc(100dvh-148px)]" : "h-[clamp(180px,32vh,360px)]"
        }
      >
        <AidpGraphCanvas
          layout={layout}
          nodes={nodes}
          edges={edges}
          selection={selection}
          onSelectNode={({ id }) => select({ kind: "node", id })}
          onSelectEdge={({ id }) => select({ kind: "edge", id })}
          isFullscreen={fullscreen}
          onToggleFullscreen={() => setFullscreen(!fullscreen)}
          insets={insets}
          fitSignal={0}
          mainNodeIds={[]}
          collapsibleNodeIds={[]}
          matchIds={new Set()}
          groups={new Map()}
          showRelations
          nodeColors={colors}
          labels={{
            canvasLabel: title,
            contextViewDetail: t("aidpKnowledge.graphContextViewDetail"),
            contextExpand: t("aidpKnowledge.graphContextExpand"),
            contextCollapse: t("aidpKnowledge.graphContextCollapse"),
            zoomIn: t("chat.sources.traceZoomIn"),
            zoomOut: t("chat.sources.traceZoomOut"),
            fit: t("chat.sources.traceFit"),
            fullscreen: t("chat.sources.traceFullscreen"),
            exitFullscreen: t("chat.sources.traceExitFullscreen"),
          }}
        />
      </div>
      <div className="flex min-h-9 flex-wrap items-center gap-x-3 border-t border-slate-100 bg-white px-3 py-2 text-xs text-slate-600">
        {detail ? (
          <button
            type="button"
            onClick={() => select(null)}
            className="flex w-full items-center gap-2 text-left"
            aria-label={t("chat.sources.traceClear")}
          >
            <span className="max-h-16 flex-1 overflow-y-auto break-all">
              {detail}
            </span>
            {typeof value === "number" && (
              <span>
                {t(
                  node ? "chat.sources.traceScore" : "aidpKnowledge.graphWeight"
                )}{" "}
                {Number(value.toFixed(4))}
              </span>
            )}
            <span aria-hidden>×</span>
          </button>
        ) : (
          Array.from(new Set(nodes.map((item) => item.type))).map((type) => (
            <span key={type} className="inline-flex items-center gap-1.5">
              <span
                className="size-2 rounded-full"
                style={{ backgroundColor: graphNodeColor(type) }}
              />
              {typeLabels.get(type) ?? type}
            </span>
          ))
        )}
      </div>
    </div>
  );
  return fullscreen ? (
    <Modal
      open
      title={title}
      onCancel={() => setFullscreen(false)}
      footer={null}
      width="100vw"
      style={{ top: 0, maxWidth: "100vw", paddingBottom: 0 }}
      styles={{ container: { borderRadius: 0, minHeight: "100dvh" } }}
    >
      {view}
    </Modal>
  ) : (
    view
  );
}
