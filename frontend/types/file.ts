// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

// File type definitions shared across file preview components

// `stream` is a document whose format is only known from the response (AIDP
// serves the original bytes for docx/xlsx/pptx/pdf/txt and a PDF conversion for
// every other format), so the stream viewer resolves the renderer itself.
export type DetectedFileType =
  | "pdf"
  | "image"
  | "markdown"
  | "csv"
  | "text"
  | "html"
  | "office"
  | "stream"
  | "unknown";

export type ImageBaseMode = "fit" | "actual";

// PDF Viewer types
export interface OutlineItem {
  title: string;
  dest: string | null;
  items?: OutlineItem[];
  pageNumber?: number;
}

export interface PdfViewerProps {
  url: string;
  fileName: string;
  /**
   * Zoom the viewer starts with. Defaults to `fit-page`, which shows a whole
   * page; `fit-width` suits surfaces that are wider than a document page, such
   * as the full-screen preview.
   */
  initialScaleMode?: ScaleMode;
  /** Show the thumbnail rail toggle. Off by default for compact previews. */
  enableThumbnails?: boolean;
  /** Optional integration for the embedded reader. Only user navigation is reported. */
  navigation?: PdfNavigation;
}

export interface PdfNavigation {
  readonly page: number;
  report: (page: number, linked?: boolean) => void;
  jump: (page: number) => void;
  connect: (jump: (page: number) => void) => () => void;
  subscribe: (onRead: (page: number) => void) => () => void;
}

export type ScaleMode = "fit-width" | "fit-page" | "actual-size" | "custom";

export interface ViewportAnchor {
  page: number;
  pageOffsetRatio: number;
}
