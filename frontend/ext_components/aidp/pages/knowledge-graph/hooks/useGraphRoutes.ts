// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type {
  AidpGraphNode,
  AidpGraphEdge,
} from "@/ext_components/aidp/shared/types/graph";
import type { GraphLayout } from "../utils/graphLayout";
import {
  createEdgeRouter,
  type EdgeRoute,
  type RoutingInput,
} from "../utils/graphRouting";

interface Reply {
  revision: number;
  routes: EdgeRoute<RoutingInput["edges"][number]>[];
}

// Keep the cache local to one canvas. Only visible geometry participates in
// routing. Selection, zoom and pan reuse the previous result.
export function useGraphRoutes(
  nodes: AidpGraphNode[],
  edges: AidpGraphEdge[],
  layout: GraphLayout
) {
  const [route] = useState(() => createEdgeRouter());
  const worker = useRef<Worker | null>(null);
  const revision = useRef(0);
  const batch = useMemo(
    () => ({ edges, layout, ids: nodes.map((n) => n.id) }),
    [nodes, edges, layout]
  );
  const [reply, setReply] = useState<{
    batch: typeof batch;
    routes: EdgeRoute[];
  } | null>(null);
  const background =
    (nodes.length >= 100 || edges.length >= 250) &&
    edges.length > 0 &&
    typeof Worker !== "undefined";
  const immediate = useMemo(
    () => (background ? null : route(batch.edges, batch.layout, batch.ids)),
    [route, background, batch]
  );
  // Keep the last small scene available when an expansion crosses the
  // Worker threshold. The identity guard only updates on geometry changes.
  if (immediate && reply?.batch !== batch) {
    setReply({ batch, routes: immediate });
  }

  useEffect(
    () => () => {
      worker.current?.terminate();
      worker.current = null;
    },
    []
  );
  useEffect(() => {
    if (!background) {
      worker.current?.terminate();
      worker.current = null;
      return;
    }
    const current = ++revision.current;
    const fallback = () => {
      worker.current?.terminate();
      worker.current = null;
      setReply({ batch, routes: route(batch.edges, batch.layout, batch.ids) });
    };
    try {
      const thread = (worker.current ??= new Worker(
        new URL("../utils/graphRouting.worker.ts", import.meta.url),
        { type: "module" }
      ));
      thread.onmessage = ({ data }: MessageEvent<Reply>) => {
        if (data.revision !== current) return;
        const links = new Map(batch.edges.map((edge) => [edge.id, edge]));
        setReply({
          batch,
          routes: data.routes.map((r) => ({
            ...r,
            edge: links.get(r.edge.id)!,
          })),
        });
      };
      thread.onerror = fallback;
      thread.addEventListener("messageerror", fallback);
      // Send only geometry and identifiers, never full node/edge attributes.
      thread.postMessage({
        revision: current,
        ids: batch.ids,
        positions: batch.layout.positions,
        radius: batch.layout.radius,
        edges: batch.edges.map(({ id, source, target }) => ({
          id,
          source,
          target,
        })),
      } satisfies RoutingInput & { revision: number });
      return () => {
        thread.onmessage = thread.onerror = null;
        thread.removeEventListener("messageerror", fallback);
      };
    } catch {
      fallback();
    }
  }, [background, batch, route]);

  return useMemo(() => {
    const ready = immediate ?? (reply?.batch === batch ? reply.routes : null);
    if (ready) return { routes: ready, pending: false };
    // Preserve stable links and their hit areas while routing the changes.
    // Drop removed links and those whose endpoints have moved immediately.
    const links = new Map(batch.edges.map((edge) => [edge.id, edge]));
    const routes: EdgeRoute[] = [];
    if (reply) {
      const previous = reply.batch.layout;
      const unchanged = (id: string) => {
        const point = batch.layout.positions[id],
          old = previous.positions[id];
        return (
          point &&
          old &&
          point.x === old.x &&
          point.y === old.y &&
          batch.layout.radius[id] === previous.radius[id]
        );
      };
      for (const r of reply.routes) {
        const edge = links.get(r.edge.id);
        if (
          edge &&
          edge.source === r.edge.source &&
          edge.target === r.edge.target &&
          unchanged(edge.source) &&
          unchanged(edge.target)
        ) {
          routes.push({ ...r, edge });
        }
      }
    }
    return { routes, pending: true };
  }, [batch, reply, immediate]);
}
