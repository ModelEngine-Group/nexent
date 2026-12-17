// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/**
 * Scheduler frequency constants
 * Options should be fetched from backend API: /api/indices/summary_frequency_options
 */

export interface FrequencyOption {
  value: string;
  label: string;
}

// API endpoint to fetch frequency options
import { withBasePath } from "@/lib/basePath";

