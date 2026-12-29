// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, type RefObject } from "react";
import type { PdfNavigation } from "@/types/file";
import type { AidpChunk } from "@/ext_components/aidp/shared/types/chunks";

export const hasPages = (chunk: AidpChunk) =>
  !!chunk.page_ids?.length &&
  chunk.page_ids.every((p) => Number.isInteger(p) && p >= 0);

// Only the native PDF reader can drive a Locate request. A converted Word
// preview is independent, even if its renderer happens to display a PDF.
export function useAidpPdfSync(
  navigation: PdfNavigation | undefined,
  readPage: (page: number) => void,
  manualPage: RefObject<boolean>
) {
  useEffect(() => {
    if (!navigation) return;
    const unsubscribe = navigation.subscribe(readPage);
    // The PDF may already be on a later page when the summary is dismissed.
    if (navigation.page && !manualPage.current) readPage(navigation.page);
    return unsubscribe;
  }, [navigation, readPage, manualPage]);
}
