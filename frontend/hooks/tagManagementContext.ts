// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { createContext } from "react";
import type { TagBucketKey } from "@/types/tagManagement";

export const TagManagementContext = createContext<{
  open?: (key: TagBucketKey) => void;
  revisions: Record<number, number>;
}>({ revisions: {} });
