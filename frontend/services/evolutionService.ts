// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { API_ENDPOINTS, fetchWithErrorHandling } from "@/services/api";
import { getAuthHeaders } from "@/lib/auth";
import type {
  TrialInput,
  OnlineRequest,
  TrialResult,
  CandidateInput,
  DiagnosisRequest,
  DiagnosisHistoryRow,
  DiagnosisFilters,
  DiagnosisReport,
  EvolutionCandidate,
  EvolutionTask,
  Preview,
  StartValues,
  TaskAction,
  TaskFilters,
  TaskList,
} from "@/types/evolution";
import type {
  AgentEvaluationCase,
  EvaluationSetCase,
  EvaluationSet,
} from "@/types/agentEvaluation";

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

async function* reportPages(run: number, signal: AbortSignal) {
  const url = API_ENDPOINTS.agentEvaluations.cases(run);
  let offset = 0;
  while (!signal.aborted) {
    const { data } = await request<{
      data: { items: AgentEvaluationCase[]; total: number };
    }>(url + "?limit=200&offset=" + offset, undefined, signal);
    yield data.items;
    offset += data.items.length;
    if (!data.items.length || offset >= data.total) break;
  }
}

export const evolutionService = {
  async diagnosisCase(run: number, id: number, signal: AbortSignal) {
    for await (const rows of reportPages(run, signal)) {
      const row = rows.find((item) => item.agent_evaluation_case_id === id);
      if (row) return row;
    }
    throw new Error("case_unavailable");
  },
  async reportAnswers(run: number, signal: AbortSignal) {
    const answers = new Map<
      number,
      { question: string; expected?: string; answer?: string }
    >();
    for await (const rows of reportPages(run, signal)) {
      for (const row of rows) {
        answers.set(row.evaluation_set_case_id, {
          question: row.inputs.query,
          expected: row.label?.answer,
          answer: row.predict?.answer,
        });
      }
    }
    return answers;
  },
  diagnosisHistory(
    page: number,
    signal: AbortSignal,
    filters: DiagnosisFilters
  ) {
    const params = new URLSearchParams({
      limit: "10",
      offset: String((page - 1) * 10),
    });
    for (const [key, value] of Object.entries(filters))
      if (value) params.set(key, value);
    return request<{ total: number; items: DiagnosisHistoryRow[] }>(
      routes.diagnosisHistory + "?" + params,
      undefined,
      signal
    );
  },
  diagnosisDetail: (id: number, signal: AbortSignal) =>
    request<{ request: DiagnosisRequest; report: DiagnosisReport }>(
      routes.diagnosisHistory + "/" + id,
      undefined,
      signal
    ),
  analyze: (params: DiagnosisRequest, signal?: AbortSignal) =>
    request<DiagnosisReport>(routes.analyze, params, signal),
  tasks: (params: TaskFilters) => request<TaskList>(routes.tasks(params)),
  task: (id: number) => request<EvolutionTask>(routes.task(id)),
  preview: (params: StartValues, signal?: AbortSignal) =>
    request<Preview>(routes.preview, params, signal),
  start: (params: StartValues & { config_digest: string }) =>
    request<{ task_id: number }>(routes.tasks(), params),
  requestOnce: (params: OnlineRequest) =>
    request<{ task_id: number }>(routes.onlineRequests, params),
  taskAction: (
    id: number,
    action: TaskAction,
    attempt_id?: number,
    includeScript?: boolean
  ) =>
    request<{ task_id?: number; status?: string }>(routes.task(id, action), {
      attempt_id,
      ...(action === "draft" && includeScript && { include_script: true }),
    }),
  candidate: (id: number) => request<EvolutionCandidate>(routes.candidate(id)),
  trial: (c: EvolutionCandidate, input: TrialInput) =>
    request<{ baseline: TrialResult; candidate: TrialResult }>(
      routes.candidate(c.candidate_id, "trial"),
      { ...input, content_digest: c.content_digest }
    ),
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
