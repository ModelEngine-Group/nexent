// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { API_ENDPOINTS, fetchWithErrorHandling } from "./api";
import { getAuthHeaders } from "@/lib/auth";
import type {
  ResourceReview,
  ResourceReviewDetail,
  ResourceReviewList,
  ResourceReviewQuery,
  ReviewDecision,
  ResourceReviewSubmission,
} from "@/types/resourceReview";
import type { ResourceType } from "@/types/resourceRepository";

export class ReviewRequestError extends Error {
  constructor(public readonly status: number) {
    super(`Review request failed (${status})`);
  }
}

async function request<T>(url: string, payload?: unknown): Promise<T> {
  const response = await fetchWithErrorHandling(url, {
    method: payload ? "POST" : "GET",
    headers: { ...getAuthHeaders(), "Content-Type": "application/json" },
    ...(payload ? { body: JSON.stringify(payload) } : {}),
  });
  if (!response.ok) throw new ReviewRequestError(response.status);
  return response.json();
}

export const fetchResourceReviews = (query: ResourceReviewQuery) =>
  request<ResourceReviewList>(API_ENDPOINTS.resourceReviews.list(query));
export const fetchResourceReview = (id: string) =>
  request<ResourceReviewDetail>(API_ENDPOINTS.resourceReviews.detail(id));
export const fetchLegacyResourceReview = (type: ResourceType, id: string) =>
  request<ResourceReviewDetail>(
    API_ENDPOINTS.resourceReviews.legacyDetail(type, id)
  );
export const decideResourceReview = (
  id: string,
  decision: ReviewDecision,
  reason: string
) =>
  request<ResourceReview>(API_ENDPOINTS.resourceReviews.decision(id), {
    decision,
    reason: reason.trim() || null,
  });

export const withdrawResourceReview = (id: string) =>
  request<{ review_id: string; withdrawn: true }>(
    API_ENDPOINTS.resourceReviews.decision(id),
    { decision: "withdraw" }
  );

export const takeDownReviewedListing = (id: string) =>
  request<{ review_id: string; taken_down: true }>(
    API_ENDPOINTS.resourceReviews.decision(id),
    { decision: "take_down" }
  );

export const submitResourceReview = (payload: ResourceReviewSubmission) =>
  request<ResourceReview>(API_ENDPOINTS.resourceReviews.submit, payload);
