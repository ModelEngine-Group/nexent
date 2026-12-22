// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { createContext } from "react";
import { useQuery, useQueryClient, useMutation } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { App } from "antd";
import { useParams, useSearchParams } from "next/navigation";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { hasRole } from "@/lib/roles";
import { evolutionService as service } from "@/services/evolutionService";
import { ApiError } from "@/services/api";
import type { EvolutionTask, TaskRow } from "@/types/evolution";

export const WorkbenchRefresh = createContext<
  ((conversationId: number) => Promise<void>) | undefined
>(undefined);

export function useEvolutionText() {
  const { t } = useTranslation();
  return (key: string, params?: Record<string, unknown>) =>
    t("evolution." + key, { defaultValue: key, ...params });
}
export function useEvolutionAccess() {
  const { canAccessRoute, isAuthzReady, user } = useAuthorizationContext();
  const { locale } = useParams();
  return {
    locale,
    scope: [user?.tenantId, user?.id],
    ready: isAuthzReady,
    center: isAuthzReady && canAccessRoute("/evolution"),
    evaluation: isAuthzReady && canAccessRoute("/evaluation"),
    observe:
      isAuthzReady &&
      canAccessRoute("/observability") &&
      hasRole(user, "SU", "OPS"),
    chat: isAuthzReady && canAccessRoute("/newchat"),
    agents: isAuthzReady && canAccessRoute("/agents"),
    skills: isAuthzReady && canAccessRoute("/resource-space"),
    workbench: isAuthzReady && canAccessRoute("/workbench"),
  };
}
// Only pass numeric references through the trace → set → candidate round trip.
export function useReviewOrigin() {
  const search = useSearchParams();
  const task = Number(search?.get("evolutionTask"));
  const candidate = Number(search?.get("candidate"));
  if (!(task > 0 && candidate > 0)) return;
  return {
    query: "&evolutionTask=" + task + "&candidate=" + candidate,
    resume: (set?: number) =>
      "/evolution/" +
      task +
      "?candidate=" +
      candidate +
      (set ? "&set=" + set : ""),
  };
}
export const inProgress = (task?: TaskRow) =>
  task?.status === "QUEUED" || task?.status === "RUNNING";
export function useEvolutionQuery<T>(
  key: unknown[],
  fn: () => Promise<T>,
  enabled = true
) {
  const { scope } = useEvolutionAccess();
  return useQuery({
    queryKey: ["evolution", ...scope, ...key],
    queryFn: fn,
    staleTime: key[0] === "candidate" ? 5000 : 0,
    enabled,
    retry: false,
  });
}
export function useTask(id: number, enabled = true) {
  const { scope } = useEvolutionAccess();
  return useQuery({
    queryKey: ["evolution", ...scope, "task", id],
    queryFn: () => service.task(id),
    staleTime: 5000,
    enabled: enabled && id > 0,
    retry: false,
    refetchInterval: (q) => (inProgress(q.state.data) ? 2500 : false),
  });
}
export function useCandidate(id?: number, task?: EvolutionTask) {
  // Validation finishes asynchronously. Reuse the task poll to refresh affected candidates.
  const attempt = task?.attempts.find((item) => item.candidate_id === id);
  return useEvolutionQuery(
    [
      "candidate",
      id,
      task?.status,
      task?.display_candidate_id,
      attempt?.candidate_status,
      task?.approved_candidate_id,
    ],
    () => service.candidate(id!),
    !!id
  );
}
export function useEvolutionError() {
  const e = useEvolutionText();
  return (error: unknown) => {
    const reason =
      error instanceof ApiError ? error.details?.reason : undefined;
    if (
      typeof reason === "string" &&
      [
        "runtime_mismatch",
        "environment_changed",
        "independent_control_required",
        "verified_answer_required",
        "evaluator_required",
        "invalid_case_selection",
        "agent_edit_required",
        "source_evaluation_mismatch",
        "source_case_changed",
        "tool_service_unavailable",
        "tool_not_replayable",
        "missing_attachment",
        "input_unavailable",
        "agent_version_changed",
        "snapshot_changed",
        "budget_exhausted",
        "session_gap",
        "evaluator_unavailable",
        "unknown_evidence",
      ].includes(reason)
    )
      return e(reason);
    const code = error instanceof ApiError ? String(error.code) : "";
    return e(
      (
        {
          "403": "forbidden",
          "404": "missing",
          "409": "conflict",
          "010108": "conflict",
          "422": "invalid",
          "160601": "invalid",
          "160602": "conflict",
        } as Record<string, string>
      )[code] || "failed"
    );
  };
}
export function useEvolutionMutation<T, R>(
  fn: (value: T) => Promise<R>,
  success?: (result: R) => void,
  refresh: string[] = []
) {
  const cache = useQueryClient();
  const { message } = App.useApp();
  const failure = useEvolutionError();
  return useMutation({
    mutationFn: fn,
    retry: false,
    onSuccess: success,
    onError: (error) => {
      message.error(failure(error));
    },
    onSettled: () =>
      Promise.all(
        ["evolution", ...refresh].map((key) =>
          cache.invalidateQueries({ queryKey: [key] })
        )
      ),
  });
}
