// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/**
 * Knowledge Base List Layout Constants
 *
 * Shared layout configuration for knowledge base list components.
 * Used by both KnowledgeBaseList (standalone page) and KnowledgeSelectorDrawer (popup).
 */

// Tag style variants for different contexts
export const KB_TAG_VARIANTS = {
  // Default gray tag (used in modal)
  default: "bg-gray-100 text-gray-600 border border-gray-200",
  // Light gray tag (used in list)
  light: "bg-gray-200 text-gray-800 border border-gray-200",
  // Green tag for model
  model: "bg-green-50 text-green-700 border border-green-200",
  // Yellow tag for model mismatch
  warning: "bg-yellow-100 text-yellow-800 border border-yellow-200",
  // Red tag for multimodal models
  red: "bg-red-50 text-red-700 border border-red-200",
} as const;
