// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { API_ENDPOINTS } from "./api";
import { getAuthHeaders } from "@/lib/auth";
import log from "@/lib/logger";
import type { MonitoringStatus } from "@/types/monitoring";

export const monitoringService = {
  fetchStatus: async (): Promise<MonitoringStatus | null> => {
    try {
      const response = await fetch(API_ENDPOINTS.monitoring.status, {
        headers: getAuthHeaders(),
      });
      const result = await response.json();
      return result.code === 0 && result.data ? result.data : null;
    } catch (error) {
      log.warn("Failed to fetch monitoring status:", error);
      return null;
    }
  },
};
