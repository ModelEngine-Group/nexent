// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useMemo, useState } from "react";
import type { AidpGraphEdge } from "@/ext_components/aidp/shared/types/graph";
import type { GraphLayout } from "../utils/graphLayout";
import {
  routeEdges,
  type EdgeRoute,
  type RoutingInput,
} from "../utils/graphRouting";

import log from "@/lib/logger";

export function useGraphRoutes(
  nodeCount: number,
  edges: AidpGraphEdge[],
  layout?: GraphLayout
) {
  const [routes, setRoutes] = useState<EdgeRoute[]>();
  const background =
    (nodeCount >= 100 || edges.length >= 250) &&
    edges.length > 0 &&
    typeof Worker !== "undefined";
  const immediate = useMemo(
    () => (layout && !background ? routeEdges(edges, layout) : undefined),
    [layout, background, edges]
  );
  useEffect(() => {
    if (!layout || !background) return;
    let worker: Worker | undefined;
    const fallback = (error: unknown) => {
      worker?.terminate();
      log.warn("AIDP edge routing worker failed", {
        nodes: nodeCount,
        edges: edges.length,
        reason: error instanceof Error ? error.name : "worker error",
      });
      setRoutes(routeEdges(edges, layout));
    };
    try {
      worker = new Worker(
        new URL("../utils/graphRouting.worker.ts", import.meta.url),
        { type: "module" }
      );
      worker.onmessage = ({
        data,
      }: MessageEvent<EdgeRoute<RoutingInput["edges"][number]>[]>) => {
        worker?.terminate();
        const byId = new Map(edges.map((edge) => [edge.id, edge]));
        setRoutes(data.map((r) => ({ ...r, edge: byId.get(r.edge.id)! })));
      };
      worker.onerror = worker.onmessageerror = fallback;
      worker.postMessage({
        positions: layout.positions,
        radius: layout.radius,
        edges: edges.map(({ id, source, target }) => ({ id, source, target })),
      } satisfies RoutingInput);
    } catch (error) {
      fallback(error);
    }
    return () => worker?.terminate();
  }, [background, edges, layout, nodeCount]);
  return immediate ?? routes;
}
