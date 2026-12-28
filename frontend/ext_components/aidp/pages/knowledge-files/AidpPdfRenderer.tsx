// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useContext } from "react";
import { PdfViewer } from "@/components/common/PdfViewer";
import { AidpPdfNavigation } from "../knowledge-file-detail/pdfNavigation";
import type { PdfViewerProps } from "@/types/file";

export function AidpPdfRenderer(props: PdfViewerProps) {
  const navigation = useContext(AidpPdfNavigation);
  return <PdfViewer {...props} navigation={navigation} enableThumbnails />;
}
