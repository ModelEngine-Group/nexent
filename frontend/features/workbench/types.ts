// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ConversationKnowledgeScope } from "@/types/knowledgeScope";

export type WorkbenchMode =
  | "generic_chat"
  | "single_agent_chat"
  | "multi_agent_chat"
  | "skill_create"
  | "agent_create";

export interface WorkbenchSkillMount {
  skill_id: number;
  config_values: Record<string, unknown>;
}

export interface WorkbenchAgentMount {
  agent_id: number;
  version_no?: number;
}

export interface WorkbenchSessionConfig {
  schema_version: 4;
  mode: WorkbenchMode;
  requested_output_tokens?: number;
  agent_mounts: WorkbenchAgentMount[];
  skill_mounts: WorkbenchSkillMount[];
  knowledge_scope?: ConversationKnowledgeScope;
}

export interface WorkbenchCapabilityPreview {
  agent_id: number;
  version_no: number;
  display_name?: string;
  default_skill_mounts: WorkbenchSkillMount[];
  default_skill_resources?: Array<{
    skill_id: number;
    name: string;
    description: string;
  }>;
  knowledge: Record<string, unknown>;
}

export interface WorkbenchBootstrap {
  schema_version: 3;
  modes: Record<WorkbenchMode, { enabled: boolean }>;
  generic_agent?: {
    agent_id?: number;
    version_no?: number;
    display_name: string;
    default_skill_resources: Array<{
      skill_id: number;
      name: string;
      description: string;
    }>;
  };
}

export interface WorkbenchResourceControls {
  agents: Array<{ id: number; name: string }>;
  skills: Array<{ id: number; name: string }>;
  onSelectAgent: () => void;
  onRemoveAgent: (id: number) => Promise<void>;
  onRemoveSkill: (id: number) => Promise<void>;
}

export interface WorkbenchComposerPresentation {
  mode: WorkbenchMode;
  onExitCreation: () => void;
  allowsSessionKnowledge?: boolean;
  onKnowledgeOpenChange?: (open: boolean) => void;
  onKnowledgeRetry?: () => void;
  knowledgePending?: boolean;
  knowledgeUnavailable?: boolean;
  actions: import("react").ReactNode;
}
