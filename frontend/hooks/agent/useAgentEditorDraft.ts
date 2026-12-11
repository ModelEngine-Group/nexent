// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useState } from "react";

import type { Agent } from "@/types/agentConfig";
import { searchAgentInfo } from "@/services/agentConfigService";
import { useAgentStore } from "@/stores/agentStore";

/**
 * Error raised when the backend reports the Agent no longer exists (HTTP 404).
 * Soft-deleted Agents keep their data, but the editor entry must explain that
 * the Agent was deleted instead of showing a generic load failure.
 */
export class AgentDeletedError extends Error {
  readonly code = "AGENT_DELETED";

  constructor() {
    super("The agent has been deleted");
    this.name = "AgentDeletedError";
  }
}

/** Read back the persisted draft on entry, including Workbench's preloaded ID. */
export function useAgentEditorDraft(agentId: number) {
  const isValidAgentId = Number.isInteger(agentId) && agentId > 0;
  const [loadState, setLoadState] = useState({
    agentId,
    hostedAgent: null as Agent | null,
    isLoading: isValidAgentId,
    error: null as Error | null,
  });
  if (!Object.is(loadState.agentId, agentId)) {
    setLoadState({
      agentId,
      isLoading: isValidAgentId,
      hostedAgent: null,
      error: null,
    });
  }

  useEffect(() => {
    if (!isValidAgentId) return;
    let cancelled = false;
    const previousAgentId = useAgentStore.getState().currentAgentId;

    void (async () => {
      try {
        const saved = await useAgentStore.getState().waitForIdle();
        if (cancelled) return;
        if (!saved) throw new Error("Failed to save the Agent draft");

        const result = await searchAgentInfo(agentId, undefined, 0);
        if (cancelled) return;
        if (!result.success || !result.data) {
          const status = "status" in result ? result.status : undefined;
          if (status === 404) throw new AgentDeletedError();
          throw new Error(result.message || "Failed to load the Agent draft");
        }
        const state = useAgentStore.getState();
        if (state.currentAgentId !== previousAgentId) {
          throw new Error("Agent context changed during synchronization");
        }
        if (Number(result.data.id) !== agentId) {
          throw new Error("Agent draft does not match the requested Agent");
        }
        if (result.data.execution_mode === "hosted") {
          setLoadState({
            agentId,
            hostedAgent: result.data,
            isLoading: false,
            error: null,
          });
          return;
        }
        if (state.currentAgentId === agentId) {
          if (!state.replaceServerSnapshot(agentId, result.data)) {
            throw new Error("Agent draft changed during synchronization");
          }
        } else {
          state.initialize(result.data);
        }
        setLoadState({
          agentId,
          hostedAgent: null,
          isLoading: false,
          error: null,
        });
      } catch (requestError) {
        if (cancelled) return;
        setLoadState({
          agentId,
          hostedAgent: null,
          isLoading: false,
          error:
            requestError instanceof Error
              ? requestError
              : new Error("Failed to load the Agent draft"),
        });
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [agentId, isValidAgentId]);

  return {
    isLoading: loadState.isLoading,
    error: loadState.error,
    hostedAgent: loadState.hostedAgent,
  };
}
