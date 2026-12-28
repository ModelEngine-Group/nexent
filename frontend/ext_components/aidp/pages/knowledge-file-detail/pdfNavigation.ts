// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { createContext } from "react";
import type { PdfNavigation } from "@/types/file";

// Only the inline PDF participates. A fullscreen viewer owns its own position.
export const AidpPdfNavigation = createContext<PdfNavigation | undefined>(
  undefined
);
