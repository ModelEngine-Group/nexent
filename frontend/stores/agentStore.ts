// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { create } from "zustand";

import { safeStringify } from "@/lib/utils";
import { queryClient } from "@/lib/queryClient";
import {
  searchAgentInfo,
  updateAgentInfo,
} from "@/services/agentConfigService";
import {
  grantQueryKeys,
  toGrantPayload,
} from "@/services/resourceGrantService";
import type { Agent, SharedSkillConfigEdits, Skill, Tool } from "@/types/agentConfig";
import {
  AIDP_NON_PERSISTED_PARAM_NAMES,
  isAidpManagedKnowledgeTool,
  isManagedKnowledgeTool,
} from "@/lib/managedKnowledgeTools";

export type AgentDraft = Pick<
  Agent,
  | "name"
  | "display_name"
  | "description"
  | "author"
  | "created_by"
  | "model"
  | "model_ids"
  | "model_names"
  | "model_params_override"
  | "unavailable_reasons"
  | "max_step"
  | "requested_output_tokens"
  | "is_main_agent"
  | "provide_run_summary"
  | "allow_chat_metadata"
  | "enable_protocol_repair_retry"
  | "enable_memory"
  | "enable_context_manager"
  | "is_a2a"
  | "verification_config"
  | "tools"
  | "prompt"
  | "business_logic_model_name"
  | "business_logic_model_id"
  | "sub_agent_id_list"
  | "sub_agent_relations"
  | "external_sub_agent_id_list"
  | "grant"
  | "greeting_message"
  | "example_questions"
  | "icon_url"
> & { skills: Skill[] };
export type AgentDraftPatch = Partial<AgentDraft>;
type SharedToolConfigEdits = Record<number, Record<string, unknown>>;

export interface AgentSaveTask {
  agentId: number;
  patch: AgentDraftPatch;
  source?: "user" | "automatic-model-reconciliation";
  signature?: string;
  sharedToolEdits?: SharedToolConfigEdits;
  collaborators?: {
    expected: { agent_id: number; version_no: number | null }[];
    resolve: () => void;
    reject: (error: unknown) => void;
  };
  skillSelection?: {
    configEdits: SharedSkillConfigEdits;
    resolve: (synced: boolean) => void;
    reject: (error: unknown) => void;
  };
}

export interface PersistedResourceBindings {
  tools?: Tool[];
  skills?: Skill[];
}

export async function refreshDraftResourceBindings(agentId: number): Promise<boolean> {
  const store = useAgentStore.getState();
  if (store.agentId !== agentId) return false;
  if (!(await store.waitForIdle())) return false;
  if (useAgentStore.getState().agentId !== agentId) return false;
  const result = await searchAgentInfo(agentId, undefined, 0);
  if (!result.success || !result.data || Number(result.data.id) !== agentId) return false;
  const applied = useAgentStore.getState().applyPersistedResourceBindings(agentId, {
    tools: result.data.tools,
    skills: result.data.skills,
  });
  if (applied) {
    void queryClient.invalidateQueries({ queryKey: ["agentSkillInstances", agentId] });
    void queryClient.invalidateQueries({ queryKey: ["toolInfo"] });
  }
  return applied;
}

interface AgentStoreState {
  agentId: number | null;
  currentAgentId: number | null;
  isReadOnly: boolean;
  promptsHidden: boolean;
  editedAgent: AgentDraft | null;
  savedAgent: AgentDraft | null;
  lastSavedAt: number | null;
  serverSnapshotRevision: number;
  queue: AgentSaveTask[];
  isGenerating: boolean;
  saveError: Error | string | null;
  lastSaveFailed: boolean;
  defaultLlmConfig: {
    id: number | null;
    name: string;
    displayName: string;
  } | null;

  initialize: (agent: Agent) => void;
  updateDraft: (patch: AgentDraftPatch) => void;
  flushDraft: () => void;
  updateAgentConfig: (patch: AgentDraftPatch) => void;
  reconcileUnavailableModels: (patch: AgentDraftPatch) => void;
  updateTools: (tools: Tool[], sharedToolEdits?: SharedToolConfigEdits) => void;
  updateSkills: (skills: AgentDraft["skills"]) => void;
  saveSkillSelection: (skills: Skill[], configEdits?: SharedSkillConfigEdits) => Promise<boolean>;
  updateSubAgentIds: (ids: number[]) => void;
  updateSubAgentRelations: (
    relations: AgentDraft["sub_agent_relations"]
  ) => void;
  saveCollaborators: (
    expected: NonNullable<AgentDraft["sub_agent_relations"]>,
    relations: NonNullable<AgentDraft["sub_agent_relations"]>
  ) => Promise<void>;
  updateExternalSubAgentIds: (ids: number[]) => void;
  applyPersistedExternalSubAgentIds: (agentId: number, ids: number[]) => void;
  setDefaultLlmConfig: (
    config: { id: number | null; name: string; displayName: string } | null
  ) => void;
  setIsGenerating: (value: boolean) => void;
  applyPersistedResourceBindings: (
    agentId: number,
    resources: PersistedResourceBindings
  ) => boolean;
  replaceServerSnapshot: (agentId: number, agent: Agent) => boolean;
  waitForIdle: () => Promise<boolean>;
  clearSaveError: () => void;
  reset: () => void;
}

const toDraft = (agent: Agent): AgentDraft => ({
  name: agent.name,
  display_name: agent.display_name || "",
  description: agent.description || "",
  author: agent.author || "",
  created_by: agent.created_by ?? null,
  model: agent.model || "",
  model_ids: agent.model_ids || [],
  model_names: agent.model_names || [],
  unavailable_reasons: agent.unavailable_reasons || [],
  max_step: agent.max_step,
  requested_output_tokens: agent.requested_output_tokens ?? null,
  is_main_agent: agent.is_main_agent ?? true,
  provide_run_summary: agent.provide_run_summary,
  allow_chat_metadata: agent.allow_chat_metadata ?? false,
  enable_protocol_repair_retry: agent.enable_protocol_repair_retry ?? false,
  enable_memory: agent.enable_memory ?? true,
  enable_context_manager: agent.enable_context_manager,
  is_a2a: agent.is_a2a,
  verification_config: agent.verification_config,
  tools: [...(agent.tools || [])],
  skills: [...(agent.skills || [])],
  prompt: agent.prompt || "",
  business_logic_model_name: agent.business_logic_model_name || "",
  business_logic_model_id: agent.business_logic_model_id || 0,
  sub_agent_id_list: agent.sub_agent_id_list || [],
  sub_agent_relations: agent.sub_agent_relations || [],
  external_sub_agent_id_list: agent.external_sub_agent_id_list || [],
  greeting_message: agent.greeting_message || "",
  example_questions: agent.example_questions || [],
  icon_url: agent.icon_url,
  // v2.6.0 per-agent inference-param overrides. Without this line the value
  // loaded from the API is dropped when the agent is converted to a draft,
  // so the override dialog always reads back empty after reopening.
  model_params_override: agent.model_params_override ?? null,
});

const cloneDraft = <T>(value: T): T => structuredClone(value);

const mergeDraft = (
  agent: AgentDraft | null,
  patch: AgentDraftPatch
): AgentDraft | null => (agent ? { ...agent, ...patch } : null);

const mergeResourcesById = <T>(
  current: T[],
  persisted: T[],
  getId: (resource: T) => number
): T[] => {
  const merged = new Map(
    current.map((resource) => [getId(resource), cloneDraft(resource)])
  );
  persisted.forEach((resource) => {
    const resourceId = getId(resource);
    const existing = merged.get(resourceId);
    merged.set(
      resourceId,
      existing ? { ...existing, ...cloneDraft(resource) } : cloneDraft(resource)
    );
  });
  return Array.from(merged.values());
};

const mergePersistedResources = (
  draft: AgentDraft | null,
  resources: PersistedResourceBindings
): AgentDraft | null => {
  if (!draft) return null;
  return {
    ...draft,
    ...(resources.tools
      ? {
          tools: mergeResourcesById(draft.tools, resources.tools, (tool) =>
            Number(tool.id)
          ),
        }
      : {}),
    ...(resources.skills
      ? {
          skills: mergeResourcesById(draft.skills, resources.skills, (skill) =>
            Number(skill.skill_id)
          ),
        }
      : {}),
  };
};

const DRAFT_SAVE_DEBOUNCE_MS = 500;
let pendingDraftPatch: AgentDraftPatch = {};
let draftSaveTimer: ReturnType<typeof setTimeout> | null = null;
let saveQueue: AgentSaveTask[] = [];
let saveQueueProcessing = false;
let idleWaiters: Array<(success: boolean) => void> = [];
const failedAutoReconciliationSignatures = new Set<string>();

const serializeModelIds = (modelIds: number[]): string =>
  JSON.stringify(modelIds);

const getModelReconciliationSignature = (
  agentId: number,
  currentModelIds: number[],
  nextModelIds: number[]
): string =>
  `${agentId}:${serializeModelIds(currentModelIds)}=>${serializeModelIds(nextModelIds)}`;

const clearAutoReconciliationFailures = (agentId: number): void => {
  const prefix = `${agentId}:`;
  failedAutoReconciliationSignatures.forEach((signature) => {
    if (signature.startsWith(prefix)) {
      failedAutoReconciliationSignatures.delete(signature);
    }
  });
};

const resolveIdleWaiters = () => {
  if (saveQueueProcessing || saveQueue.length > 0) {
    return;
  }

  const success = !useAgentStore.getState().lastSaveFailed;
  const waiters = idleWaiters;
  idleWaiters = [];
  waiters.forEach((resolve) => resolve(success));
};

const hasPendingSaveWork = (): boolean =>
  saveQueueProcessing ||
  saveQueue.length > 0 ||
  draftSaveTimer !== null ||
  Object.keys(pendingDraftPatch).length > 0;

const canApplyPersistedState = (
  state: AgentStoreState,
  agentId: number
): boolean =>
  state.agentId === agentId &&
  state.currentAgentId === agentId &&
  state.editedAgent !== null &&
  state.savedAgent !== null &&
  !hasPendingSaveWork();

const clearPendingDraftSave = () => {
  if (draftSaveTimer) {
    clearTimeout(draftSaveTimer);
    draftSaveTimer = null;
  }
  pendingDraftPatch = {};
};

const applyQueuedPatches = (
  savedAgent: AgentDraft | null,
  queue: AgentSaveTask[]
): AgentDraft | null =>
  queue.reduce(
    (draft, task) => task.collaborators || task.skillSelection
      ? draft
      : mergeDraft(draft, task.patch),
    savedAgent ? cloneDraft(savedAgent) : null
  );

const toAgentPayload = (
  agentId: number,
  patch: AgentDraftPatch,
  configEdits?: SharedSkillConfigEdits
) => ({
  agent_id: agentId,
  ...(patch.name !== undefined ? { name: patch.name } : {}),
  ...(patch.display_name !== undefined
    ? { display_name: patch.display_name }
    : {}),
  ...(patch.description !== undefined
    ? { description: patch.description }
    : {}),
  ...(patch.author !== undefined ? { author: patch.author } : {}),
  ...(patch.icon_url !== undefined ? { icon_url: patch.icon_url } : {}),
  ...(patch.model_ids !== undefined ? { model_ids: patch.model_ids } : {}),
  ...(patch.max_step !== undefined ? { max_steps: patch.max_step } : {}),
  ...(patch.requested_output_tokens !== undefined
    ? { requested_output_tokens: patch.requested_output_tokens }
    : {}),
  ...(patch.is_main_agent !== undefined
    ? { is_main_agent: patch.is_main_agent }
    : {}),
  ...(patch.provide_run_summary !== undefined
    ? { provide_run_summary: patch.provide_run_summary }
    : {}),
  ...(patch.allow_chat_metadata !== undefined
    ? { allow_chat_metadata: patch.allow_chat_metadata }
    : {}),
  ...(patch.enable_memory !== undefined
    ? { enable_memory: patch.enable_memory }
    : {}),
  ...(patch.enable_protocol_repair_retry !== undefined
    ? { enable_protocol_repair_retry: patch.enable_protocol_repair_retry }
    : {}),
  ...(patch.is_a2a !== undefined ? { is_a2a: patch.is_a2a } : {}),
  ...(patch.enable_context_manager !== undefined
    ? { enable_context_manager: patch.enable_context_manager }
    : {}),
  ...(patch.verification_config !== undefined
    ? { verification_config: patch.verification_config }
    : {}),
  ...(patch.business_logic_model_name !== undefined
    ? { business_logic_model_name: patch.business_logic_model_name }
    : {}),
  ...(patch.business_logic_model_id !== undefined
    ? { business_logic_model_id: patch.business_logic_model_id }
    : {}),
  ...(patch.prompt !== undefined ? { prompt: patch.prompt } : {}),
  ...(patch.tools !== undefined
    ? {
        enabled_tool_ids: patch.tools
          .filter(
            (tool) => !tool.is_skill_dependency_only &&
              (tool.is_available !== false || tool.config_source === "tool" || isManagedKnowledgeTool(tool))
          )
          .map((tool) => Number(tool.id))
          .filter(Number.isFinite),
      }
    : {}),
  ...(patch.skills !== undefined
    ? {
        enabled_skill_ids: patch.skills
          .map((skill) => Number(skill.skill_id))
          .filter(Number.isFinite),
        skill_instances: patch.skills
          .map((skill) => ({
            skill_id: Number(skill.skill_id),
            enabled: true,
            config_values: skill.config_source === "tool"
              ? configEdits?.[Number(skill.skill_id)] ?? {}
              : skill.config_values ?? {},
          }))
          .filter((skill) => Number.isFinite(skill.skill_id)),
      }
    : {}),
  ...(patch.sub_agent_id_list !== undefined
    ? { related_agent_ids: patch.sub_agent_id_list }
    : {}),
  ...(patch.sub_agent_relations !== undefined
    ? {
        related_agents: patch.sub_agent_relations.map((relation) => ({
          agent_id: relation.agent_id,
          version_no: relation.version_no ?? 0,
        })),
      }
    : {}),
  ...(patch.external_sub_agent_id_list !== undefined
    ? { related_external_agent_ids: patch.external_sub_agent_id_list }
    : {}),
  // An empty item list is a real change that removes every group grant.
  ...(patch.grant !== undefined ? { grant: toGrantPayload(patch.grant) } : {}),
  ...(patch.greeting_message !== undefined
    ? { greeting_message: patch.greeting_message }
    : {}),
  ...(patch.example_questions !== undefined
    ? { example_questions: patch.example_questions }
    : {}),
  ...(patch.model_params_override !== undefined
    ? { model_params_override: patch.model_params_override }
    : {}),
});

const toToolParams = (tool: Tool): Record<string, unknown> =>
  (tool.initParams ?? []).reduce<Record<string, unknown>>(
    (params, parameter) => {
      if (
        isAidpManagedKnowledgeTool(tool) &&
        AIDP_NON_PERSISTED_PARAM_NAMES.has(parameter.name)
      ) {
        return params;
      }
      if (parameter.value !== undefined && (parameter.value !== null || tool.config_source === "tool")) {
        params[parameter.name] = parameter.value;
      }
      return params;
    },
    {}
  );

const areToolParamsEqual = (left: Tool, right: Tool): boolean => {
  const leftParams = toToolParams(left);
  const rightParams = toToolParams(right);
  const leftKeys = Object.keys(leftParams).sort();
  const rightKeys = Object.keys(rightParams).sort();

  if (leftKeys.length !== rightKeys.length) return false;
  return leftKeys.every((key, index) => {
    if (key !== rightKeys[index]) return false;

    const leftValue = safeStringify(leftParams[key]);
    const rightValue = safeStringify(rightParams[key]);
    return leftValue !== null && leftValue === rightValue;
  });
};

function sharedToolPatches(
  tools: Tool[],
  savedTools: Tool[],
  edits?: SharedToolConfigEdits,
): SharedToolConfigEdits {
  const patches: SharedToolConfigEdits = {};
  for (const tool of tools) {
    if (tool.config_source !== "tool" || tool.is_skill_dependency_only || tool.is_available === false) continue;
    const toolId = Number(tool.id);
    const baseline = savedTools.find((saved) => Number(saved.id) === toolId);
    const previous = baseline ? toToolParams(baseline) : {};
    const fields = edits ? edits[toolId] ?? {} : Object.fromEntries(
      Object.entries(toToolParams(tool)).filter(([key, value]) =>
        safeStringify(value) !== safeStringify(previous[key])
      )
    );
    if (Object.keys(fields).length) patches[toolId] = fields;
  }
  return patches;
}

function ordinaryToolPatches(currentTools: Tool[], savedTools: Tool[]): SharedToolConfigEdits {
  const patches: SharedToolConfigEdits = {};
  const previous = new Map(savedTools.map((tool) => [Number(tool.id), tool]));
  for (const tool of currentTools) {
    const saved = previous.get(Number(tool.id));
    if (tool.is_available === false || tool.is_skill_dependency_only || tool.config_source === "tool" ||
      saved?.config_source === "tool" || (saved && areToolParamsEqual(tool, saved))) continue;
    patches[Number(tool.id)] = toToolParams(tool);
  }
  return patches;
}

async function processSaveQueue(): Promise<void> {
  if (saveQueueProcessing) {
    return;
  }

  saveQueueProcessing = true;
  let drainHadFailure = false;

  try {
    while (true) {
      const task = saveQueue[0];
      if (!task) {
        return;
      }

      useAgentStore.setState({ saveError: null });

      try {
        const savedAgent = useAgentStore.getState().savedAgent;
        const toolPatches = task.patch.tools
          ? sharedToolPatches(task.patch.tools, savedAgent?.tools ?? [], task.sharedToolEdits)
          : {};
        const ordinaryPatches = task.patch.tools
          ? ordinaryToolPatches(task.patch.tools, savedAgent?.tools ?? [])
          : {};
        const result = await updateAgentInfo(
          task.collaborators
            ? {
                agent_id: task.agentId,
                related_agents: (task.patch.sub_agent_relations ?? []).map(
                  ({ agent_id, version_no }) => ({ agent_id, version_no })
                ),
                expected_related_agents: task.collaborators.expected,
              }
            : {
                ...toAgentPayload(task.agentId, task.patch, task.skillSelection?.configEdits),
                ...(Object.keys(toolPatches).length ? { shared_tool_params: toolPatches } : {}),
                ...(Object.keys(ordinaryPatches).length ? { tool_params: ordinaryPatches } : {}),
              }
        );
        if (!result.success) {
          throw result.error ?? new Error(result.message);
        }
        void queryClient.invalidateQueries({ queryKey: ["agents"] });
        // Readers of the stored grants, such as the group's resource list, must
        // not keep the grants that were just replaced.
        if (task.patch.grant !== undefined) {
          void queryClient.invalidateQueries({
            queryKey: grantQueryKeys.resource("agent", String(task.agentId)),
          });
          void queryClient.invalidateQueries({
            queryKey: ["grants-by-group"],
          });
        }

        const readBackSkills = task.patch.skills !== undefined &&
          [...task.patch.skills, ...(savedAgent?.skills ?? [])].some((skill) => skill.config_source === "tool");
        const readBackTools = task.patch.tools !== undefined &&
          [...task.patch.tools, ...(savedAgent?.tools ?? [])].some((tool) => tool.config_source === "tool");
        const refreshed = readBackSkills || readBackTools
          ? await searchAgentInfo(task.agentId, undefined, 0).catch(() => undefined)
          : undefined;
        const bindings = refreshed?.success && Number(refreshed.data?.id) === task.agentId
          ? { skills: refreshed.data?.skills, tools: refreshed.data?.tools }
          : undefined;

        const currentState = useAgentStore.getState();
        if (currentState.agentId !== task.agentId || saveQueue[0] !== task) {
          return;
        }

        saveQueue = saveQueue.slice(1);
        useAgentStore.setState((state) => {
          const confirmed = { ...task.patch, ...bindings };
          // A saved credential must never become a cached plaintext fallback after a failed refresh.
          if (readBackTools && !bindings) delete confirmed.tools;
          if (readBackSkills && !bindings) delete confirmed.skills;
          const savedAgent = mergeDraft(state.savedAgent, confirmed);
          return {
            ...(task.skillSelection || readBackTools || bindings
              ? { editedAgent: mergeDraft(applyQueuedPatches(savedAgent, saveQueue), pendingDraftPatch) }
              : task.collaborators
                ? { editedAgent: mergeDraft(state.editedAgent, task.patch) }
                : {}),
            savedAgent,
            lastSavedAt: Date.now(),
            lastSaveFailed:
              drainHadFailure || saveQueue.length > 0
                ? state.lastSaveFailed
                : false,
          };
        });
        if (task.skillSelection) {
          void queryClient.invalidateQueries({ queryKey: ["agentSkillInstances", task.agentId] });
          if (readBackSkills) void queryClient.invalidateQueries({ queryKey: ["toolInfo"] });
          task.skillSelection.resolve(!readBackSkills || Boolean(bindings));
        }
        if (readBackTools) {
          void queryClient.invalidateQueries({ queryKey: ["agentSkillInstances", task.agentId] });
          void queryClient.invalidateQueries({ queryKey: ["toolInfo"] });
        }
        task.collaborators?.resolve();
      } catch (error) {
        const currentState = useAgentStore.getState();
        if (currentState.agentId !== task.agentId || saveQueue[0] !== task) {
          return;
        }
        if (task.collaborators) {
          saveQueue = saveQueue.slice(1);
          task.collaborators.reject(error);
          continue;
        }
        drainHadFailure = true;

        if (
          task.source === "automatic-model-reconciliation" &&
          task.signature
        ) {
          failedAutoReconciliationSignatures.add(task.signature);
        }

        saveQueue = saveQueue.slice(1);
        useAgentStore.setState((state) => ({
          editedAgent: mergeDraft(
            applyQueuedPatches(
              state.savedAgent,
              saveQueue
            ),
            pendingDraftPatch
          ),
          lastSaveFailed: true,
          saveError:
            error instanceof Error ? error : "Failed to save agent changes",
        }));
        task.skillSelection?.reject(error);
      }
    }
  } finally {
    saveQueueProcessing = false;
    resolveIdleWaiters();
    if (saveQueue.length > 0) {
      void processSaveQueue();
    }
  }
}

export const useAgentStore = create<AgentStoreState>((set) => {
  const enqueue = (
    patch: AgentDraftPatch,
    options: Pick<AgentSaveTask, "source" | "signature" | "sharedToolEdits"> = {}
  ) => {
    const { agentId, isReadOnly } = useAgentStore.getState();
    if (agentId === null || isReadOnly) {
      return;
    }

    if (
      options.source === "automatic-model-reconciliation" &&
      options.signature &&
      failedAutoReconciliationSignatures.has(options.signature)
    ) {
      return;
    }

    if (options.source !== "automatic-model-reconciliation") {
      if (patch.model_ids !== undefined) {
        clearAutoReconciliationFailures(agentId);
      }
    }

    const task: AgentSaveTask = {
      agentId,
      patch: cloneDraft(patch),
      ...options,
    };
    saveQueue = [...saveQueue, task];
    set((state) => ({
      editedAgent: mergeDraft(state.editedAgent, task.patch),
      saveError: null,
    }));
    void processSaveQueue();
  };

  return {
    agentId: null,
    currentAgentId: null,
    isReadOnly: true,
    promptsHidden: false,
    editedAgent: null,
    savedAgent: null,
    lastSavedAt: null,
    serverSnapshotRevision: 0,
    queue: [],
    isGenerating: false,
    saveError: null,
    lastSaveFailed: false,
    defaultLlmConfig: null,

    initialize: (agent) => {
      clearPendingDraftSave();
      saveQueue.forEach((task) =>
        (task.collaborators ?? task.skillSelection)?.reject(new Error("Agent changed"))
      );
      saveQueue = [];
      const agentId = Number(agent.id);
      const draft = toDraft(agent);
      set((state) => ({
        agentId,
        currentAgentId: agentId,
        isReadOnly: agent.permission === "READ_ONLY",
        promptsHidden: agent.prompts_hidden === true,
        editedAgent: cloneDraft(draft),
        savedAgent: cloneDraft(draft),
        lastSavedAt: null,
        serverSnapshotRevision: state.serverSnapshotRevision + 1,
        isGenerating: false,
        saveError: null,
        lastSaveFailed: false,
      }));
    },

    updateDraft: (patch) => {
      const draftPatch = cloneDraft(patch);

      set((state) => ({
        editedAgent: mergeDraft(state.editedAgent, draftPatch),
        saveError: null,
      }));

      pendingDraftPatch = { ...pendingDraftPatch, ...draftPatch };

      if (draftSaveTimer) {
        clearTimeout(draftSaveTimer);
      }
      draftSaveTimer = setTimeout(() => {
        draftSaveTimer = null;
        useAgentStore.getState().flushDraft();
      }, DRAFT_SAVE_DEBOUNCE_MS);
    },
    flushDraft: () => {
      if (draftSaveTimer) {
        clearTimeout(draftSaveTimer);
        draftSaveTimer = null;
      }

      const patch = pendingDraftPatch;
      pendingDraftPatch = {};
      if (Object.keys(patch).length > 0) {
        enqueue(patch);
      }
    },
    updateAgentConfig: enqueue,
    reconcileUnavailableModels: (patch) => {
      const { agentId, editedAgent, isReadOnly } = useAgentStore.getState();
      const nextModelIds = patch.model_ids;
      if (
        agentId === null ||
        isReadOnly ||
        !editedAgent ||
        nextModelIds === undefined
      ) {
        return;
      }

      const currentModelIds = editedAgent.model_ids ?? [];
      if (
        serializeModelIds(currentModelIds) === serializeModelIds(nextModelIds)
      ) {
        return;
      }

      enqueue(patch, {
        source: "automatic-model-reconciliation",
        signature: getModelReconciliationSignature(
          agentId,
          currentModelIds,
          nextModelIds
        ),
      });
    },
    updateTools: (tools, sharedToolEdits) => enqueue({ tools }, { sharedToolEdits }),
    updateSkills: (skills) => enqueue({ skills }),
    saveSkillSelection: (skills, configEdits = {}) => {
      const { agentId, isReadOnly, flushDraft } = useAgentStore.getState();
      if (agentId === null || isReadOnly) {
        return Promise.reject(new Error("Agent cannot be edited"));
      }
      flushDraft();
      return new Promise((resolve, reject) => {
        saveQueue = [...saveQueue, {
          agentId,
          patch: { skills: cloneDraft(skills) },
          skillSelection: { configEdits: cloneDraft(configEdits), resolve, reject },
        }];
        void processSaveQueue();
      });
    },
    updateSubAgentIds: (sub_agent_id_list) => enqueue({ sub_agent_id_list }),
    updateSubAgentRelations: (sub_agent_relations) =>
      enqueue({ sub_agent_relations }),
    saveCollaborators: (expected, relations) => {
      const state = useAgentStore.getState();
      if (state.agentId === null || state.isReadOnly) {
        return Promise.reject(new Error("Agent cannot be edited"));
      }
      state.flushDraft();
      const agentId = state.agentId;
      return new Promise((resolve, reject) => {
        saveQueue = [
          ...saveQueue,
          {
            agentId,
            patch: {
              sub_agent_id_list: relations.map((relation) => relation.agent_id),
              sub_agent_relations: relations,
            },
            collaborators: {
              expected: expected.map(({ agent_id, version_no }) => ({
                agent_id,
                version_no,
              })),
              resolve,
              reject,
            },
          },
        ];
        void processSaveQueue();
      });
    },
    updateExternalSubAgentIds: (external_sub_agent_id_list) =>
      enqueue({ external_sub_agent_id_list }),
    applyPersistedExternalSubAgentIds: (agentId, external_sub_agent_id_list) =>
      set((state) => {
        if (
          state.agentId !== agentId ||
          state.currentAgentId !== agentId ||
          !state.editedAgent ||
          !state.savedAgent
        ) {
          return state;
        }
        const patch = { external_sub_agent_id_list };
        return {
          editedAgent: mergeDraft(state.editedAgent, patch),
          savedAgent: mergeDraft(state.savedAgent, patch),
        };
      }),
    setDefaultLlmConfig: (defaultLlmConfig) => set({ defaultLlmConfig }),
    setIsGenerating: (isGenerating) => set({ isGenerating }),
    applyPersistedResourceBindings: (agentId, resources) => {
      let applied = false;
      set((state) => {
        if (!canApplyPersistedState(state, agentId)) return state;
        applied = true;
        return {
          editedAgent: mergePersistedResources(state.editedAgent, resources),
          savedAgent: mergePersistedResources(state.savedAgent, resources),
          saveError: null,
          lastSaveFailed: false,
        };
      });
      return applied;
    },
    replaceServerSnapshot: (agentId, agent) => {
      if (Number(agent.id) !== agentId) return false;

      const draft = toDraft(agent);
      let replaced = false;
      set((state) => {
        if (!canApplyPersistedState(state, agentId)) return state;
        replaced = true;
        return {
          isReadOnly: agent.permission === "READ_ONLY",
          promptsHidden: agent.prompts_hidden === true,
          editedAgent: cloneDraft(draft),
          savedAgent: cloneDraft(draft),
          serverSnapshotRevision: state.serverSnapshotRevision + 1,
          saveError: null,
          lastSaveFailed: false,
        };
      });
      return replaced;
    },
    waitForIdle: () => {
      useAgentStore.getState().flushDraft();
      return new Promise((resolve) => {
        if (!saveQueueProcessing && saveQueue.length === 0) {
          resolve(!useAgentStore.getState().lastSaveFailed);
          return;
        }

        idleWaiters.push(resolve);
      });
    },
    clearSaveError: () => set({ saveError: null }),
    reset: () => {
      clearPendingDraftSave();
      saveQueue.forEach((task) =>
        (task.collaborators ?? task.skillSelection)?.reject(new Error("Agent changed"))
      );
      saveQueue = [];
      failedAutoReconciliationSignatures.clear();
      set((state) => ({
        agentId: null,
        currentAgentId: null,
        isReadOnly: true,
        promptsHidden: false,
        editedAgent: null,
        savedAgent: null,
        lastSavedAt: null,
        serverSnapshotRevision: state.serverSnapshotRevision + 1,
        isGenerating: false,
        saveError: null,
        lastSaveFailed: false,
      }));
    },
  };
});
