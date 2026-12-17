// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export interface MemoryItem {
  id: string
  memory: string
  user_id: string
  agent_id: string
  agent_name: string
  update_date: string
}

export interface MemoryGroup {
  title: string
  key: string
  items: MemoryItem[]
}

// Page size
export const pageSize = 4

// Use memory hook options interface
export interface UseMemoryOptions {
  visible: boolean
  currentUserId: string
  currentTenantId: string
  message?: any
}
