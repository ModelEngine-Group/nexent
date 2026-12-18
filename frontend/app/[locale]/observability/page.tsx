// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import type { StepReference } from "@/types/evolution";
import { ExecutionDrawer } from "./components/TrajectoryDrawer";
import { effectiveRoles } from "@/lib/roles";
import { ObservabilityAccess } from "./components/ObservabilityAccess";
import { ObservabilityCenter } from "./components/ObservabilityCenter";
import "./trajectory.css";

export default function ObservabilityPage() {
  return (
    <ObservabilityAccess>
      {(user) => (
        <ObservabilityCenter
          key={JSON.stringify([user.id, user.tenantId, effectiveRoles(user)])}
          user={user}
        />
      )}
    </ObservabilityAccess>
  );
}

// Public entry for report and candidate evidence. Keep the originating page mounted.
export function EvidenceStep({
  reference,
  close,
}: {
  reference: StepReference;
  close: () => void;
}) {
  const { trajectory_id, conversation_id, node_id } = reference;
  if (!trajectory_id || !conversation_id || !node_id) return null;
  return (
    <ObservabilityAccess>
      {(user) => (
        <ExecutionDrawer
          key={JSON.stringify([user.id, user.tenantId, reference])}
          reference={{ ...reference, trajectory_id, conversation_id }}
          onClose={close}
        />
      )}
    </ObservabilityAccess>
  );
}
