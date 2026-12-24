// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  createContext,
  useCallback,
  useContext,
  useState,
  useRef,
  useEffect,
  type ReactNode,
} from "react";
import type { TrajectoryListState } from "@/types/trajectory";
import type { DiagnosisSource, DiagnosisReport } from "@/types/evolution";
import { evolutionService } from "@/services/evolutionService";

function initial(scope: string) {
  return {
    scope,
    sources: [] as DiagnosisSource[],
    objective: "",
    deep: false,
    selected: [] as string[],
    origin: undefined as TrajectoryListState | undefined,
    report: null as DiagnosisReport | null,
    opening: undefined as number | undefined,
    lastViewed: undefined as number | undefined,
    retryTitles: new Map<DiagnosisSource, string>(),
    loading: false,
    error: false,
  };
}

function useInvestigation(scope: string) {
  const [state, set] = useState(() => initial(scope));
  const detailRequest = useRef<AbortController | null>(null);
  const submission = useRef<AbortController | null>(null);
  function leaveView() {
    detailRequest.current?.abort();
    // Detach from submission without cancelling the server job.
    submission.current = null;
  }
  if (state.scope !== scope) set(initial(scope));
  useEffect(() => leaveView, [scope]);
  function select(sources: DiagnosisSource[], origin?: TrajectoryListState) {
    leaveView();
    set({ ...initial(scope), sources, origin, lastViewed: state.lastViewed });
  }
  function cancel() {
    if (state.lastViewed) void openHistory(state.lastViewed);
    else select([]);
  }
  function retryFailed() {
    const failed = state.report?.items.filter(
      (item) => item.status === "failed"
    );
    if (failed?.length)
      edit({
        sources: failed.map((item) => item.source),
        retryTitles: new Map(
          failed.map((item) => [
            item.source,
            item.title || item.question?.slice(0, 40) || "",
          ])
        ),
        selected: [],
        report: null,
        origin: undefined,
      });
  }
  function edit(patch: Partial<typeof state>) {
    set((previous) =>
      previous.scope === scope ? { ...previous, ...patch } : previous
    );
  }
  async function openHistory(id: number) {
    leaveView();
    const request = new AbortController();
    detailRequest.current = request;
    set({ ...initial(scope), opening: id, loading: true });
    try {
      const saved = await evolutionService.diagnosisDetail(id, request.signal);
      if (!request.signal.aborted)
        set({
          ...initial(scope),
          ...saved.request,
          deep: saved.request.mode === "deep",
          lastViewed: id,
          report: { ...saved.report, history_id: id },
        });
    } catch {
      if (!request.signal.aborted)
        edit({ error: true, loading: false, opening: undefined });
    }
  }
  async function start() {
    if (submission.current) return;
    leaveView();
    const request = new AbortController();
    submission.current = request;
    edit({
      loading: true,
      error: false,
      report: null,
      selected: [],
    });
    try {
      const report = await evolutionService.analyze(
        {
          sources: state.sources,
          objective: state.objective,
          mode: state.deep ? "deep" : "auto",
        },
        request.signal
      );
      if (submission.current === request)
        edit({ report, lastViewed: report.history_id, loading: false });
    } catch {
      if (submission.current === request)
        edit({ error: true, loading: false, opening: undefined });
    } finally {
      if (submission.current === request) submission.current = null;
    }
  }
  const refreshReport = useCallback(
    (report: DiagnosisReport) => {
      set((previous) =>
        previous.scope === scope &&
        previous.report?.history_id === report.history_id &&
        (previous.report?.job_status === "queued" ||
          previous.report?.job_status === "running")
          ? { ...previous, report }
          : previous
      );
    },
    [scope]
  );
  return {
    ...state,
    select,
    edit,
    start,
    openHistory,
    cancel,
    retryFailed,
    refreshReport,
  };
}

const Investigation = createContext<ReturnType<typeof useInvestigation> | null>(
  null
);

export function DiagnosisProvider({
  scope,
  children,
}: {
  scope: string;
  children: ReactNode;
}) {
  const value = useInvestigation(scope);
  return (
    <Investigation.Provider value={value}>{children}</Investigation.Provider>
  );
}

export function useOptionalDiagnosis() {
  return useContext(Investigation);
}

export function useDiagnosis() {
  const value = useContext(Investigation);
  if (!value) throw new Error("DiagnosisProvider is required");
  return value;
}
