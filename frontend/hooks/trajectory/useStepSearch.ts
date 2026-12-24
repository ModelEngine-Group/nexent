// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { invalidatesTrajectory } from "@/lib/trajectory";
import { reviewKey, searchSources } from "@/lib/trajectoryRounds";
import { trajectoryService } from "@/services/trajectoryService";
import type { Source, TraceSource } from "@/types/evolution";
import type {
  StepSearchFilters,
  StepSearchHit,
  StepSearchPage,
  StepSearchRequest,
  StepSearchTarget,
  StepVerification,
} from "@/types/trajectory";

function initialFilters(
  target: StepSearchTarget,
  startedAt?: string | null
): StepSearchFilters {
  const day = 86400000;
  const now = Date.now();
  const origin = Date.parse(startedAt ?? "");
  const end = Number.isFinite(origin)
    ? Math.max(origin + 1000, Math.min(now, origin + 3 * day))
    : now;
  return {
    ...target,
    started_from: new Date(end - 7 * day).toISOString(),
    started_to: new Date(end).toISOString(),
    behavior: "all",
    page_size: 20,
  };
}

// Both the opaque page chain and the private review notes live only in this drawer.
export function useStepSearch(
  target: StepSearchTarget,
  startedAt?: string | null
) {
  const [initial] = useState(() => initialFilters(target, startedAt));
  const [filters, setFilters] = useState(initial);
  const [page, setPage] = useState<StepSearchPage>();
  const [cursors, setCursors] = useState<string[]>([]);
  const [selected, setSelected] = useState(new Map<string, StepSearchHit>());
  const [reviews, setReviews] = useState(new Map<string, StepVerification>());
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<unknown>();
  const active = useRef<AbortController | null>(null);
  const sources = useMemo(
    () => searchSources([...selected.values()]),
    [selected]
  );

  const clear = useCallback(() => {
    setSelected(new Map());
    setReviews(new Map());
  }, []);

  const request = useCallback(
    (params: StepSearchRequest, receive: (data: StepSearchPage) => void) => {
      active.current?.abort();
      const controller = new AbortController();
      active.current = controller;
      return trajectoryService
        .searchSteps(params, controller.signal)
        .then((data) => {
          if (!controller.signal.aborted) receive(data);
        })
        .catch((cause: unknown) => {
          if (controller.signal.aborted) return;
          clear();
          setPage(undefined);
          setCursors([]);
          setError(cause);
        })
        .finally(() => {
          if (!controller.signal.aborted) setBusy(false);
        });
    },
    [clear]
  );

  const apply = useCallback(
    (next: StepSearchFilters) => {
      clear();
      setBusy(true);
      setError(undefined);
      setPage(undefined);
      setFilters(next);
      setCursors([]);
      return request(next, setPage);
    },
    [clear, request]
  );

  useEffect(() => {
    void request(initial, setPage);
    return () => active.current?.abort();
  }, [request, initial]);

  function toggle(hit: StepSearchHit) {
    setSelected((prev) => {
      const next = new Map(prev);
      if (!next.delete(hit.trajectory_id)) next.set(hit.trajectory_id, hit);
      return next;
    });
  }

  function review(source: Source, value: StepVerification) {
    setReviews((prev) => {
      const next = new Map(prev);
      if (value.outcome === "unknown") next.delete(reviewKey(source));
      else if (value.reason.trim()) next.set(reviewKey(source), value);
      return next;
    });
  }

  function navigate(chain: string[]) {
    if (!page || busy) return;
    setBusy(true);
    const cursor = chain.at(-1);
    return request(
      {
        ...filters,
        ...(cursor ? { cursor } : { snapshot_id: page.snapshot_id }),
      },
      (data) => {
        setPage(data);
        setCursors(chain);
      }
    );
  }

  function confirm(onConfirmed: (refs: TraceSource[]) => void) {
    if (!page || busy || !sources.length || sources.length > 2000) return;
    setBusy(true);
    return request({ ...filters, snapshot_id: page.snapshot_id }, () =>
      onConfirmed(sources)
    );
  }

  return {
    filters,
    page,
    selected,
    sources,
    reviews,
    busy,
    error,
    stale: invalidatesTrajectory(error),
    apply,
    toggle,
    review,
    confirm,
    clear,
    pageNumber: cursors.length + 1,
    previous: () =>
      cursors.length ? navigate(cursors.slice(0, -1)) : undefined,
    next: () =>
      page?.next_cursor ? navigate([...cursors, page.next_cursor]) : undefined,
    recheck: () => navigate(cursors),
  };
}
