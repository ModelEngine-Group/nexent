// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/**
 * Skill repository service for tenant marketplace listing API calls.
 */

import { submitResourceReview } from "./resourceReviewService";
import type { ResourceReview } from "@/types/resourceReview";
import { API_ENDPOINTS, fetchWithErrorHandling } from "./api";
import { getAuthHeaders } from "@/lib/auth";
import log from "@/lib/logger";
import type {
  MyEditableSkillListParams,
  MyEditableSkillListResponse,
  MyEditableSkillCountsResponse,
  SkillRepositoryListingCreatePayload,
  SkillRepositoryListingDetail,
  SkillRepositoryListingItem,
  SkillRepositoryListingListParams,
  SkillRepositoryListingListResponse,
  SkillRepositoryListingStatus,
} from "@/types/skillRepository";

export async function fetchLocalSkillArchive(skillId: number): Promise<Blob> {
  const response = await fetchWithErrorHandling(API_ENDPOINTS.skills.exportById(skillId), {
    headers: getAuthHeaders(),
  });
  return response.blob();
}

export async function fetchSkillRepositoryListings(
  params?: SkillRepositoryListingListParams
): Promise<SkillRepositoryListingListResponse> {
  try {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.skillRepository.listings(params),
      {
        method: "GET",
        headers: getAuthHeaders(),
      }
    );

    if (!response.ok) {
      throw new Error(
        `Failed to fetch skill repository listings: ${response.statusText}`
      );
    }

    return response.json();
  } catch (error) {
    log.error("Error fetching skill repository listings:", error);
    throw error;
  }
}

export async function fetchSkillRepositoryTagStats(): Promise<
  Array<{ tag: string; count: number }>
> {
  const response = await fetchWithErrorHandling(
    API_ENDPOINTS.skillRepository.tagStats,
    { method: "GET", headers: getAuthHeaders() }
  );
  if (!response.ok)
    throw new Error("Failed to fetch skill repository tag stats");
  const data = (await response.json()) as {
    items?: Array<{ tag: string; count: number }>;
  };
  return data.items ?? [];
}

export async function fetchSkillRepositoryListingDetail(
  skillRepositoryId: number
): Promise<SkillRepositoryListingDetail> {
  try {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.skillRepository.detail(skillRepositoryId),
      {
        method: "GET",
        headers: getAuthHeaders(),
      }
    );

    if (!response.ok) {
      throw new Error(
        `Failed to fetch skill repository listing detail: ${response.statusText}`
      );
    }

    return response.json();
  } catch (error) {
    log.error("Error fetching skill repository listing detail:", error);
    throw error;
  }
}

export async function fetchMyEditableSkills(
  params?: MyEditableSkillListParams
): Promise<MyEditableSkillListResponse> {
  try {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.skillRepository.mineSkills(params),
      {
        method: "GET",
        headers: getAuthHeaders(),
      }
    );

    if (!response.ok) {
      throw new Error(
        `Failed to fetch my editable skills: ${response.statusText}`
      );
    }

    return response.json();
  } catch (error) {
    log.error("Error fetching my editable skills:", error);
    throw error;
  }
}

export async function fetchMyEditableSkillCounts(): Promise<MyEditableSkillCountsResponse> {
  try {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.skillRepository.mineSkillCounts,
      {
        method: "GET",
        headers: getAuthHeaders(),
      }
    );

    if (!response.ok) {
      throw new Error(
        `Failed to fetch my editable skill counts: ${response.statusText}`
      );
    }

    return response.json();
  } catch (error) {
    log.error("Error fetching my editable skill counts:", error);
    throw error;
  }
}

export async function createSkillRepositoryListing(
  skillId: number,
  payload: SkillRepositoryListingCreatePayload
): Promise<ResourceReview> {
  return submitResourceReview({
    resource_type: "skill",
    source_resource_id: String(skillId),

    submit_description: payload.content,
    listing_fields: {
      icon: payload.icon,
      tags: payload.tags,
      category_id: payload.category_id,
    },
  });
}

export async function updateSkillRepositoryStatus(
  skillRepositoryId: number,
  status: SkillRepositoryListingStatus,
  content?: string
): Promise<SkillRepositoryListingItem> {
  try {
    const response = await fetchWithErrorHandling(
      API_ENDPOINTS.skillRepository.updateStatus(skillRepositoryId),
      {
        method: "PATCH",
        headers: {
          ...getAuthHeaders(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          status,
          ...(content != null && content !== "" ? { content } : {}),
        }),
      }
    );

    if (!response.ok) {
      throw new Error(
        `Failed to update skill repository status: ${response.statusText}`
      );
    }

    return response.json();
  } catch (error) {
    log.error("Error updating skill repository status:", error);
    throw error;
  }
}

export async function installSkillFromRepository(
  skillRepositoryId: number,
  payload?: { target_name?: string }
): Promise<{ skill_id?: number; name?: string }> {
  try {
    const response = await fetch(
      API_ENDPOINTS.skillRepository.install(skillRepositoryId),
      {
        method: "POST",
        headers: {
          ...getAuthHeaders(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload ?? {}),
      }
    );

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      const detail = errorData?.detail ?? errorData?.message;
      const error = new Error(
        typeof detail === "string"
          ? detail
          : response.status === 409
            ? "Skill already exists"
            : `Failed to copy skill from repository: ${response.statusText}`
      ) as Error & { status?: number; detail?: unknown };
      error.status = response.status;
      error.detail = detail;
      throw error;
    }
    return response.json();
  } catch (error) {
    if (error instanceof Error && "status" in error) {
      throw error;
    }
    log.error("Error copying skill from repository:", error);
    throw error;
  }
}

const skillRepositoryService = {
  fetchSkillRepositoryListings,
  fetchSkillRepositoryTagStats,
  fetchSkillRepositoryListingDetail,
  fetchMyEditableSkills,
  fetchMyEditableSkillCounts,
  createSkillRepositoryListing,
  updateSkillRepositoryStatus,
  installSkillFromRepository,
};

export default skillRepositoryService;

export async function uninstallSkillRepositoryCopy(
  repositoryId: number,
  skillId: number
): Promise<void> {
  const response = await fetchWithErrorHandling(
    API_ENDPOINTS.skillRepository.uninstallCopy(repositoryId, skillId),
    {
      method: "DELETE",
      headers: getAuthHeaders(),
    }
  );
  if (!response.ok)
    throw new Error(`Could not uninstall Skill copy (${response.status})`);
}

export async function deleteLocalRepositorySkill(
  skillId: number
): Promise<void> {
  const response = await fetchWithErrorHandling(
    API_ENDPOINTS.skillRepository.deleteLocal(skillId),
    {
      method: "DELETE",
      headers: getAuthHeaders(),
    }
  );
  if (!response.ok)
    throw new Error(`Could not delete Skill (${response.status})`);
}
