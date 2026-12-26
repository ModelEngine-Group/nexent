// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useRef, useState } from "react";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import log from "@/lib/logger";
import type { GraphMap } from "../utils/overview";

type Progress = {
  job_id: string;
  stage: "queued" | "reading" | "layout" | "packing" | "ready" | "failed";
  error?: string;
  rows: number;
  total: number;
  nodes: number;
  seconds: Record<string, number>;
};

function decode(
  worker: Worker,
  bytes: ArrayBuffer,
  count: number,
  signal: AbortSignal
) {
  return new Promise<{ part: GraphMap; decodeMs: number; indexMs: number }>(
    (resolve, reject) => {
      signal.onabort = () => reject(signal.reason);
      worker.onmessage = ({ data }) =>
        data.error ? reject(new Error(data.error)) : resolve(data);
      worker.onerror = reject;
      worker.postMessage({ bytes, count }, [bytes]);
    }
  );
}

export function useGraphOverview(id: string) {
  const [map, setMap] = useState<GraphMap>();
  const [progress, setProgress] = useState<Progress>();
  const [failure, setFailure] = useState("");
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), [id]);

  async function generate() {
    if (active.current) return;
    const controller = (active.current = new AbortController());
    const signal = controller.signal,
      started = performance.now();
    const call = aidpKnowledgeService.graphOverview.bind(aidpKnowledgeService);
    let job: string | undefined, worker: Worker | undefined;
    setFailure("");
    try {
      const request = await call(id, "POST", undefined, undefined, signal);
      let status: Progress = await request.json();
      job = status.job_id;
      while (!signal.aborted) {
        setProgress(status);
        if (status.stage === "failed") throw new Error(status.error);
        if (status.stage === "ready") break;
        await new Promise((resolve) => setTimeout(resolve, 1000));
        status = await (await call(id, "GET", job, undefined, signal)).json();
      }
      signal.throwIfAborted();
      worker = new Worker(
        new URL("../utils/overview.worker.ts", import.meta.url),
        { type: "module" }
      );
      let next: GraphMap | undefined;
      for (const name of ["overview", "topology", "lookup"]) {
        const before = performance.now();
        const bytes = await (
          await call(id, "GET", job, name, signal)
        ).arrayBuffer();
        const downloadMs = performance.now() - before;
        signal.throwIfAborted();
        const { part, decodeMs, indexMs } = await decode(
          worker,
          bytes,
          status.nodes,
          signal
        );
        signal.throwIfAborted();
        next = Object.assign({}, next, part);
        if (!map || name === "lookup") setMap(next);
        log.info("Graph overview", {
          job,
          name,
          downloadMs,
          decodeMs,
          indexMs,
          elapsedMs: performance.now() - started,
        });
        performance.mark("graph:" + job + ":" + name, {
          detail: {
            downloadMs,
            decodeMs,
            indexMs,
            elapsedMs: performance.now() - started,
          },
        });
      }
    } catch (error) {
      setMap(map);
      if (!signal.aborted) {
        setFailure(error instanceof Error ? error.message : String(error));
      }
    } finally {
      worker?.terminate();
      if (active.current === controller) {
        active.current = null;
        setProgress(undefined);
      }
      if (job)
        void call(id, "DELETE", job).catch((error) =>
          log.warn("Graph release", error)
        );
    }
  }
  return {
    map,
    progress,
    generate,
    failure,
    cancel: () => active.current?.abort(),
  };
}
