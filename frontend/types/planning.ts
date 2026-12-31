// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export interface PlanContent {
  title: string;
  steps: {
    id: string;
    title: string;
    description: string;
    status?: "pending" | "completed" | "skipped";
  }[];
}

export interface ReviewPlan extends PlanContent {
  planId: string;
}

export interface PlanStep {
  id: string;
  title: string;
  description?: string;
  status: string;
}

export interface PlanData {
  planId?: string;
  title: string;
  steps: PlanStep[];
}
