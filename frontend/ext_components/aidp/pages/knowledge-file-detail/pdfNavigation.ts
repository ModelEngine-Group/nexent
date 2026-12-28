// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { createContext } from "react";
import type { PdfNavigation } from "@/types/file";

// Only the inline PDF participates. A fullscreen viewer owns its own position.
export const AidpPdfNavigation = createContext<PdfNavigation | undefined>(
  undefined
);

// Keep the page while the chunks tab is unmounted. Scrolling either pane
// should not rerender the entire file detail or refresh the preview stream.
export function createPdfNavigation(): PdfNavigation {
  let page = 0;
  let reader: ((page: number) => void) | undefined;
  let listener: ((page: number) => void) | undefined;
  return {
    get page() {
      return page;
    },
    report(next, linked = false) {
      if (next === page) return;
      page = next;
      if (!linked) listener?.(next);
    },
    jump(next) {
      reader?.(next);
    },
    connect(jump) {
      reader = jump;
      return () => {
        reader = undefined;
      };
    },
    subscribe(onRead) {
      listener = onRead;
      return () => {
        listener = undefined;
      };
    },
  };
}
