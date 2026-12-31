// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useCallback, useState, useSyncExternalStore } from "react";

import type { AgentAutomationProposalData } from "@/types/agentAutomation";
import { getProposalDeadlineError } from "./errorMessage";

function useDeadlineReached(deadline: number) {
  const reached = useCallback(() => Date.now() >= deadline, [deadline]);
  const subscribe = useCallback(
    (notify: () => void) => {
      if (!Number.isFinite(deadline) || reached()) return () => {};
      let timer: number;
      const check = () => {
        const remaining = deadline - Date.now();
        if (remaining <= 0) notify();
        else
          timer = window.setTimeout(check, Math.min(remaining, 2_147_483_647));
      };
      check();
      return () => window.clearTimeout(timer);
    },
    [deadline, reached]
  );
  return useSyncExternalStore(subscribe, reached, () => false);
}

export function useProposalDeadline(
  proposal: AgentAutomationProposalData,
  readOnly: boolean
) {
  const pending =
    !readOnly &&
    proposal.proposal_id &&
    !proposal.confirmed_task_id &&
    proposal.ui_state !== "PREPARING";
  const trigger = proposal.task?.schedule_trigger;
  const start =
    pending && trigger?.mode === "ONCE" ? Date.parse(trigger.start_at) : NaN;
  const expiry =
    pending && proposal.expires_at ? Date.parse(proposal.expires_at) : NaN;
  const expired = useDeadlineReached(expiry);
  const passed = useDeadlineReached(start);

  // A server rejection wins over a slow client clock until this draft is edited.
  const [rejection, setRejection] = useState<{
    proposalId: number;
    startAt?: string;
    reason: "EXECUTION_TIME_PASSED" | "PROPOSAL_EXPIRED";
  }>();
  const reason =
    pending && rejection?.proposalId === proposal.proposal_id
      ? rejection?.reason
      : undefined;
  const draftExpired = expired || reason === "PROPOSAL_EXPIRED";
  const timePassed =
    passed ||
    (reason === "EXECUTION_TIME_PASSED" &&
      rejection?.startAt === trigger?.start_at);

  function recordDeadlineError(error: unknown) {
    const reason = getProposalDeadlineError(error);
    if (reason && proposal.proposal_id) {
      setRejection({
        proposalId: proposal.proposal_id,
        startAt: trigger?.start_at,
        reason,
      });
    }
    return reason;
  }

  function canConfirm() {
    if (!pending || !proposal.proposal_id || draftExpired || timePassed)
      return false;
    // A background tab can defer timer callbacks until after the next click.
    const now = Date.now();
    const missed = now >= start;
    const expired = now >= expiry;
    if (!missed && !expired) return true;
    setRejection({
      proposalId: proposal.proposal_id,
      startAt: trigger?.start_at,
      reason: expired ? "PROPOSAL_EXPIRED" : "EXECUTION_TIME_PASSED",
    });
    return false;
  }

  return { draftExpired, timePassed, canConfirm, recordDeadlineError };
}
