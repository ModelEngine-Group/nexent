// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useQuery } from "@tanstack/react-query";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import knowledgeBaseService from "@/services/knowledgeBaseService";
import { fetchSkillsList } from "@/services/skillService";

export interface ComposerKnowledgeBase {
  id: string;
  name: string;
  description: string;
  embeddingModel?: string;
}

export interface ComposerSkill {
  id: string;
  name: string;
  description: string;
  tags: string[];
}

/**
 * Authorized knowledge bases used to resolve saved composer labels.
 */
export function useComposerKnowledgeBases(enabled = true, aidp = false) {
  const { user } = useAuthorizationContext();
  return useQuery<ComposerKnowledgeBase[]>({
    queryKey: [
      "composerKnowledgeBases",
      user?.tenantId,
      user?.id,
      aidp ? "aidp" : "local",
    ],
    enabled: enabled && Boolean(user?.tenantId && user.id),
    queryFn: async (): Promise<ComposerKnowledgeBase[]> => {
      const bases = aidp
        ? knowledgeBaseService.mapAidpKnowledgeBasesToKnowledgeBases(
            (await knowledgeBaseService.getAidpKnowledgeBasesAll()).value || []
          )
        : (
            await knowledgeBaseService.getKnowledgeBasesInfo(
              true,
              false,
              null,
              null,
              undefined,
              { strict: true }
            )
          ).knowledgeBases || [];
      return bases
        .filter((kb) => aidp || kb.knowledge_id != null)
        .map((kb) => ({
          id: String(aidp ? kb.id : kb.knowledge_id),
          name: kb.display_name || kb.name,
          description: kb.description || "",
          embeddingModel: String(
            kb.embeddingModelId ?? kb.embeddingModel ?? ""
          ),
        }));
    },
    staleTime: 30_000,
  });
}

/**
 * Real skills for the composer quick panel.
 */
export function useComposerSkills(enabled = true) {
  return useQuery<ComposerSkill[]>({
    queryKey: ["composerSkills"],
    enabled,
    queryFn: async (): Promise<ComposerSkill[]> => {
      const skills = await fetchSkillsList();
      return skills.map((skill) => ({
        id: String(skill.skill_id),
        name: skill.name,
        description: skill.description || "",
        tags: skill.tags || [],
      }));
    },
    staleTime: 30_000,
  });
}
