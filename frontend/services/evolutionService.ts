// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { API_ENDPOINTS, fetchWithErrorHandling } from "@/services/api";
import { getAuthHeaders } from "@/lib/auth";
import type {
  CandidateInput,
  EvolutionCandidate,
  EvolutionTask,
  Preview,
  StartValues,
  TaskAction,
  TaskFilters,
  TaskList,
} from "@/types/evolution";
import type { EvaluationSetCase, EvaluationSet } from "@/types/agentEvaluation";

const routes = API_ENDPOINTS.evolution;
async function request<T>(
  path: string,
  body?: object,
  signal?: AbortSignal
): Promise<T> {
  const response = await fetchWithErrorHandling(path, {
    headers: getAuthHeaders(),
    signal,
    ...(body ? { method: "POST", body: JSON.stringify(body) } : {}),
  });
  return response.json();
}

async function items<T>(url: string) {
  const response = await request<T[] | { data?: T[]; items?: T[] }>(url);
  return Array.isArray(response)
    ? response
    : (response.items ?? response.data ?? []);
}

export const evolutionService = {
  tasks: (params: TaskFilters) => request<TaskList>(routes.tasks(params)),
  task: (id: number) => request<EvolutionTask>(routes.task(id)),
  preview: (params: StartValues, signal?: AbortSignal) =>
    request<Preview>(routes.preview, params, signal),
  start: (params: StartValues & { config_digest: string }) =>
    request<{ task_id: number }>(routes.tasks(), params),
  taskAction: (id: number, action: TaskAction, attempt_id?: number) =>
    request<{ task_id?: number; status?: string }>(routes.task(id, action), {
      attempt_id,
    }),
  candidate: (id: number) => request<EvolutionCandidate>(routes.candidate(id)),
  candidateAction: (
    candidate: EvolutionCandidate,
    action: "revisions" | "validate" | "approve" | "publish" | "reject",
    input: CandidateInput = {}
  ) =>
    request<Partial<EvolutionCandidate>>(
      routes.candidate(candidate.candidate_id, action),
      { ...input, content_digest: candidate.content_digest }
    ),
  agents: () =>
    items<{ agent_id: number; name: string; display_name?: string }>(
      API_ENDPOINTS.agent.publishedList
    ),
  versions: (id: number) =>
    items<{ version_no: number; version_name?: string; status: string }>(
      API_ENDPOINTS.agent.versions.list(id)
    ),
  sets: () => items<EvaluationSet>(API_ENDPOINTS.evaluationSets.list),
  evaluators: () =>
    items<{
      evaluator_id: number;
      name: string;
      status: string;
      pass_threshold?: number;
    }>(API_ENDPOINTS.evaluators.list),
  async cases(id: number) {
    const rows: EvaluationSetCase[] = [];
    const url = new URL(
      API_ENDPOINTS.evaluationSets.cases(id),
      window.location.origin
    );
    url.searchParams.set("limit", "100");
    while (true) {
      url.searchParams.set("offset", String(rows.length));
      const { data, total } = await request<{
        data: EvaluationSetCase[];
        total: number;
      }>(url.toString());
      rows.push(...data);
      if (!data.length || rows.length >= total) return rows;
    }
  },
};
