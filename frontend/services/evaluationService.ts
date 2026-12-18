// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { API_ENDPOINTS, fetchWithErrorHandling } from "./api";
import { STATUS_CODES } from "@/const/auth";
import { getAuthHeaders } from "@/lib/auth";
import { buildEvaluationTaskQuery } from "@/lib/evaluationTaskFilters";

import type {
  AgentEvaluationCase,
  AgentEvaluationRun,
  EvaluationSet,
  EvaluationSetCase,
} from "@/types/agentEvaluation";

import type {
  Source,
  TraceCase,
  TraceReview,
  TraceSource,
  TaskTracePreview,
} from "@/types/evolution";

export const evaluationService = {
  async tracePreview<T extends "shared" | "task" = "shared">(
    sources: T extends "task" ? TraceSource[] : Source[],
    evaluation_set_id?: number,
    purpose?: T,
    signal?: AbortSignal
  ): Promise<T extends "task" ? TaskTracePreview : TraceReview> {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.evaluationSets.tracePreview,
      {
        method: "POST",
        headers: getAuthHeaders(),
        signal,
        body: JSON.stringify({ sources, evaluation_set_id, purpose }),
      }
    );
    return response.json();
  },
  async traceImport(request: {
    evaluation_set_id?: number;
    new_set_name?: string;
    cases: (TraceCase & { review: "human_verified" })[];
  }): Promise<{
    evaluation_set_id: number;
    added_case_ids: number[];
    skipped_sources: Source[];
  }> {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.evaluationSets.traceImport,
      {
        method: "POST",
        headers: getAuthHeaders(),
        body: JSON.stringify(request),
      }
    );
    return response.json();
  },
  downloadEvaluationSetTemplate: async (): Promise<Blob> => {
    const resp = await fetch(API_ENDPOINTS.evaluationSets.template, {
      headers: getAuthHeaders(),
    });
    if (resp.status !== STATUS_CODES.SUCCESS) {
      let msg = "Download template failed";
      try {
        const result = await resp.json();
        msg = result.detail || result.message || msg;
      } catch {
        // ignore
      }
      throw new Error(msg);
    }
    return await resp.blob();
  },

  listEvaluationSets: async (params?: {
    limit?: number;
    offset?: number;
  }): Promise<EvaluationSet[]> => {
    const url = new URL(
      API_ENDPOINTS.evaluationSets.list,
      window.location.origin
    );
    if (params?.limit != null)
      url.searchParams.set("limit", String(params.limit));
    if (params?.offset != null)
      url.searchParams.set("offset", String(params.offset));

    const resp = await fetch(url.toString(), {
      headers: getAuthHeaders(),
    });
    const result = await resp.json();
    if (resp.status !== STATUS_CODES.SUCCESS) {
      throw new Error(
        result.detail || result.message || "List evaluation sets failed"
      );
    }
    return result.data || [];
  },

  listEvaluationSetCases: async (
    evaluationSetId: number,
    params?: { limit?: number; offset?: number }
  ): Promise<EvaluationSetCase[]> => {
    const url = new URL(
      API_ENDPOINTS.evaluationSets.cases(evaluationSetId),
      window.location.origin
    );
    if (params?.limit != null)
      url.searchParams.set("limit", String(params.limit));
    if (params?.offset != null)
      url.searchParams.set("offset", String(params.offset));

    const resp = await fetch(url.toString(), {
      headers: getAuthHeaders(),
    });
    const result = await resp.json();
    if (resp.status !== STATUS_CODES.SUCCESS) {
      throw new Error(
        result.detail || result.message || "List evaluation set cases failed"
      );
    }
    return result.data || [];
  },

  createAgentEvaluation: async (params: {
    agent_id: number;
    evaluation_set_id: number;
    judge_model_id: number;
    evaluator_ids?: number[];
    field_mappings?: Record<string, unknown>;
  }): Promise<AgentEvaluationRun> => {
    const resp = await fetch(API_ENDPOINTS.agentEvaluations.create, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify(params),
    });
    const result = await resp.json();
    if (resp.status !== STATUS_CODES.SUCCESS) {
      throw new Error(
        result.detail || result.message || "Create evaluation failed"
      );
    }
    return result.data;
  },

  listAgentEvaluations: async (
    agentIds: number[],
    params?: { limit?: number; offset?: number }
  ): Promise<AgentEvaluationRun[]> => {
    const url = new URL(
      API_ENDPOINTS.agentEvaluations.list,
      window.location.origin
    );
    const query = new URLSearchParams(buildEvaluationTaskQuery(agentIds));
    if (params?.limit != null) query.set("limit", String(params.limit));
    if (params?.offset != null) query.set("offset", String(params.offset));
    url.search = query.toString();

    const resp = await fetch(url.toString(), { headers: getAuthHeaders() });
    const result = await resp.json();
    if (resp.status !== STATUS_CODES.SUCCESS) {
      throw new Error(
        result.detail || result.message || "List evaluations failed"
      );
    }
    return result.data || [];
  },

  getAgentEvaluation: async (
    evaluationId: number
  ): Promise<AgentEvaluationRun> => {
    const resp = await fetch(
      API_ENDPOINTS.agentEvaluations.detail(evaluationId),
      {
        headers: getAuthHeaders(),
      }
    );
    const result = await resp.json();
    if (resp.status !== STATUS_CODES.SUCCESS) {
      throw new Error(
        result.detail || result.message || "Get evaluation failed"
      );
    }
    return result.data;
  },

  downloadEvaluationReport: async (evaluationId: number): Promise<Blob> => {
    const resp = await fetch(
      API_ENDPOINTS.agentEvaluations.report(evaluationId),
      {
        headers: getAuthHeaders(),
      }
    );
    if (!resp.ok) {
      let msg = "Download report failed";
      try {
        const result = await resp.json();
        msg = result.detail || result.message || msg;
      } catch {
        // ignore
      }
      throw new Error(msg);
    }
    return await resp.blob();
  },

  listAgentEvaluationCases: async (
    evaluationId: number,
    params?: { limit?: number; offset?: number }
  ): Promise<AgentEvaluationCase[]> => {
    const url = new URL(
      API_ENDPOINTS.agentEvaluations.cases(evaluationId),
      window.location.origin
    );
    if (params?.limit != null)
      url.searchParams.set("limit", String(params.limit));
    if (params?.offset != null)
      url.searchParams.set("offset", String(params.offset));

    const resp = await fetch(url.toString(), { headers: getAuthHeaders() });
    const result = await resp.json();
    if (resp.status !== STATUS_CODES.SUCCESS) {
      throw new Error(
        result.detail || result.message || "List evaluation cases failed"
      );
    }
    return result.data || [];
  },

  deleteEvaluationSet: async (setId: number): Promise<void> => {
    const resp = await fetch(API_ENDPOINTS.evaluationSets.delete(setId), {
      method: "DELETE",
      headers: getAuthHeaders(),
    });
    if (!resp.ok) {
      const result = await resp.json().catch(() => ({}));
      throw new Error(
        result.detail || result.message || "Delete evaluation set failed"
      );
    }
  },

  exportEvaluationSet: async (
    setId: number,
    setName: string
  ): Promise<void> => {
    const resp = await fetch(API_ENDPOINTS.evaluationSets.export(setId), {
      headers: getAuthHeaders(),
    });
    if (!resp.ok) {
      let msg = "Export evaluation set failed";
      try {
        const result = await resp.json();
        msg = result.detail || result.message || msg;
      } catch {
        // ignore
      }
      throw new Error(msg);
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${setName}.xlsx`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  exportEvaluators: async (evaluatorIds: number[]): Promise<void> => {
    const resp = await fetch(API_ENDPOINTS.evaluators.export, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ evaluator_ids: evaluatorIds }),
    });
    if (!resp.ok) {
      let msg = "Export evaluators failed";
      try {
        const result = await resp.json();
        msg = result.detail || result.message || msg;
      } catch {
        // ignore
      }
      throw new Error(msg);
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "evaluators_export.json";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  importEvaluators: async (
    file: File
  ): Promise<{
    imported: number;
    skipped: number;
    errors: Array<{ index: number; name?: string; reason: string }>;
  }> => {
    const formData = new FormData();
    formData.append("file", file);
    const resp = await fetch(API_ENDPOINTS.evaluators.import, {
      method: "POST",
      headers: {
        "User-Agent": "AgentFrontEnd/1.0",
      },
      body: formData,
    });
    const result = await resp.json();
    if (resp.status !== STATUS_CODES.SUCCESS) {
      throw new Error(
        result.detail || result.message || "Import evaluators failed"
      );
    }
    return result.data;
  },

  deleteAgentEvaluation: async (evaluationId: number): Promise<void> => {
    const resp = await fetch(
      API_ENDPOINTS.agentEvaluations.delete(evaluationId),
      {
        method: "DELETE",
        headers: getAuthHeaders(),
      }
    );
    if (!resp.ok) {
      const result = await resp.json().catch(() => ({}));
      throw new Error(
        result.detail || result.message || "Delete evaluation failed"
      );
    }
  },
};
