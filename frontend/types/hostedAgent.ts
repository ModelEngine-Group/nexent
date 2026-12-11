// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export interface HostedArtifact {
  artifact_id: string;
  filename: string;
  image_id: string;
  architecture: string;
  archive_sha256: string;
  declared_contract_version: string;
}

export interface HostedConfigInput {
  name: string;
  description: string;
  artifact_id: string | null;
  resource_profile: "small" | "medium";
  model_id: number | null;
  workspace_policy: "private";
  ingroup_permission: "PRIVATE" | "READ_ONLY" | "EDIT";
  group_ids: number[];
  draft_revision: number;
}

export interface HostedConfig extends HostedConfigInput {
  agent_id: number;
  artifact: HostedArtifact | null;
  current_version_no: number;
}

export type HostedAction = "publish" | "rollback" | "start" | "stop" | "test";

export interface HostedOperationInput {
  action: HostedAction;
  draft_revision: number;
  prompt?: string;
  target_version_no?: number;
  version_name?: string;
  release_note?: string;
}

export interface HostedOperation {
  operation_id: string;
  action: HostedAction;
  status: "pending" | "running" | "succeeded" | "failed" | "conflict";
  version_no?: number | null;
  test_run_id?: string | null;
  error?: string | null;
}

export interface HostedDeployment {
  deployment_id: string;
  version_no: number;
  status: string;
  health?: "ready" | "unavailable" | "stopped" | "unknown";
  checked_at?: string | null;
  verified_contract_version?: string | null;
  session_count?: number | null;
  image_id: string;
  artifact_id: string;
  resource_profile: string;
}

export interface HostedTestEvent {
  seq: number;
  type: "text" | "tool" | "terminal" | "error";
  content: string;
}
