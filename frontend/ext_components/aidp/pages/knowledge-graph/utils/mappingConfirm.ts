// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { AidpGraphMappingRecord } from "@/ext_components/aidp/shared/types/graph";

/**
 * AIDP marks LLM-generated alias mappings with an empty confirm_source.
 * Any non-empty source (for example "manual") means the mapping is confirmed.
 */
export const isMappingConfirmed = (
  mapping: Pick<AidpGraphMappingRecord, "confirm_source"> | null | undefined
): boolean => Boolean(mapping?.confirm_source?.trim());
