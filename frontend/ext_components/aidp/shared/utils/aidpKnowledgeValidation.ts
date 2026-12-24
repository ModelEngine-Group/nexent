// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { TFunction } from "i18next";

import { AIDP_KNOWLEDGE_BASE_NAME_PATTERN } from "../const/knowledge";
import { characterCount } from "./aidpOntologyValidation";

export const validKbName = (name = "") =>
  AIDP_KNOWLEDGE_BASE_NAME_PATTERN.test(name.trim());

// Nexent's create request currently limits the description to 255 characters.
export const descriptionLimit = (creating: boolean) => (creating ? 255 : 256);
export const validKbDescription = (text = "", creating = false) => {
  const size = characterCount(text.trim());
  return size > 0 && size <= descriptionLimit(creating);
};

export const validTopK = (value: unknown) =>
  typeof value === "number" &&
  Number.isInteger(value) &&
  value >= 1 &&
  value <= 100;

export const kbFieldChanged = (value = "", original?: string) =>
  value.trim() !== original?.trim();

export const kbNameRule = (t: TFunction, original?: string) => ({
  validator: async (_: unknown, value = "") => {
    if (kbFieldChanged(value, original) && !validKbName(value))
      throw new Error(t("aidpKnowledge.kbNameInvalid"));
  },
});
export const kbDescriptionRule = (
  t: TFunction,
  creating: boolean,
  original?: string
) => ({
  validator: async (_: unknown, value = "") => {
    if (kbFieldChanged(value, original) && !validKbDescription(value, creating))
      throw new Error(
        t("aidpKnowledge.validation.kbDescription", {
          max: descriptionLimit(creating),
        })
      );
  },
});

export const topKRule = (t: TFunction) => ({
  validator: async (_: unknown, value: unknown) => {
    if (!validTopK(value)) throw new Error(t("aidpKnowledge.validation.topK"));
  },
});
