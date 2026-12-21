// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/** Shared client-side limits for ontology forms. Values mirror the AIDP contract. */

import type { TFunction } from "i18next";

export const ONTOLOGY_NAME_MAX_CHARS = 64;
export const ONTOLOGY_NAME_MAX_BYTES = 64;
export const ONTOLOGY_DESCRIPTION_MAX_CHARS = 512;
export const ONTOLOGY_DESCRIPTION_MAX_BYTES = 512;
export const METADATA_FIELD_NAME_MAX_BYTES = 64;
export const METADATA_FIELD_LIMIT = 20;
export const ENTITY_API_NAME_MAX_CHARS = 64;
export const ENTITY_NAME_MAX_BYTES = 64;
export const ENTITY_DESCRIPTION_MAX_CHARS = 512;
export const ENTITY_DESCRIPTION_MAX_BYTES = 512;
export const RULE_LIMIT = 100;
export const RULE_NAME_MAX_BYTES = 128;
export const RULE_DESCRIPTION_MAX_BYTES = 512;
const NAME_FORBIDDEN_CHARS = "%*\\[{]}|'\"<>?";
const RULE_DESCRIPTION_FORBIDDEN_CHARS = "\x60" + NAME_FORBIDDEN_CHARS;
const RESERVED_FIELDS = new Set([
  "document_name",
  "original_file_name",
  "uploader",
  "source",
  "upload_time",
  "last_update_time",
]);
export const PROPERTY_MAX_BYTES = 8192;
export const characterCount = (text: string): number => Array.from(text).length;
export const validOntologySearch = (text: string) =>
  characterCount(text.trim()) <= 128;

export const utf8ByteLength = (value: string): number =>
  new TextEncoder().encode(value).length;

/** Counter text for byte-limited inputs, e.g. `18/64 字节`. */
export const byteCountText = (
  value: string,
  maxBytes: number,
  unit: string
): string => `${utf8ByteLength(value.trim())}/${maxBytes} ${unit}`;

export const validateOntologyName = (
  value: string,
  t: TFunction
): string | null => {
  const name = value.trim();
  return /^[a-zA-Z_\u4e00-\u9fa5][a-zA-Z0-9_\u4e00-\u9fa5]*$/.test(name) &&
    utf8ByteLength(name) <= ONTOLOGY_NAME_MAX_BYTES
    ? null
    : t("aidpKnowledge.validation.domainName");
};

export const validateOntologyDescription = (
  value: string,
  t: TFunction
): string | null => {
  const description = value.trim();
  if (description.length > ONTOLOGY_DESCRIPTION_MAX_CHARS) {
    return t("aidpKnowledge.ontologyDescriptionTooLongChars", {
      max: ONTOLOGY_DESCRIPTION_MAX_CHARS,
      current: description.length,
    });
  }
  const bytes = utf8ByteLength(description);
  if (bytes > ONTOLOGY_DESCRIPTION_MAX_BYTES) {
    return t("aidpKnowledge.ontologyDescriptionTooLongBytes", {
      max: ONTOLOGY_DESCRIPTION_MAX_BYTES,
      current: bytes,
    });
  }
  return null;
};

export const validateEntityName = (
  value: string,
  t: TFunction
): string | null => {
  const name = value.trim();
  return name && utf8ByteLength(name) <= ENTITY_NAME_MAX_BYTES
    ? null
    : t("aidpKnowledge.validation.entityName");
};

export const validateEntityDescription = (
  value: string,
  t: TFunction
): string | null => {
  const description = value.trim();
  const bytes = utf8ByteLength(description);
  if (bytes > ENTITY_DESCRIPTION_MAX_BYTES) {
    return t("aidpKnowledge.ontologyEntityDescriptionTooLongBytes", {
      max: ENTITY_DESCRIPTION_MAX_BYTES,
      current: bytes,
    });
  }
  return null;
};

const nameError = (
  name: string,
  field: boolean,
  t: TFunction
): string | null => {
  const chars = [
    ...new Set(
      Array.from(name).filter((char) => NAME_FORBIDDEN_CHARS.includes(char))
    ),
  ].join(" ");
  const invalidLength =
    !name ||
    (field
      ? utf8ByteLength(name) > METADATA_FIELD_NAME_MAX_BYTES
      : utf8ByteLength(name) > RULE_NAME_MAX_BYTES);
  if (invalidLength) {
    const limit = field
      ? t("aidpKnowledge.validation.fieldName")
      : t("aidpKnowledge.validation.ruleName");
    return chars
      ? t("aidpKnowledge.validation.nameAndChars", { limit, chars })
      : limit;
  }
  return chars ? t("aidpKnowledge.validation.forbidden", { chars }) : null;
};

export const validateRuleName = (value: string, t: TFunction) =>
  nameError(value.trim(), false, t);

export const validateRuleDescription = (
  value: string,
  t: TFunction
): string | null => {
  const description = value.trim();
  if (
    Array.from(description).some((char) =>
      RULE_DESCRIPTION_FORBIDDEN_CHARS.includes(char)
    )
  ) {
    return t("aidpKnowledge.ontologyRuleDescriptionInvalidChars", {
      chars: RULE_DESCRIPTION_FORBIDDEN_CHARS.split("").join(" "),
    });
  }
  const bytes = utf8ByteLength(description);
  if (bytes > RULE_DESCRIPTION_MAX_BYTES) {
    return t("aidpKnowledge.ontologyRuleDescriptionTooLongBytes", {
      max: RULE_DESCRIPTION_MAX_BYTES,
      current: bytes,
    });
  }
  return null;
};

export const validateFieldName = (
  value: string,
  t: TFunction,
  otherNames: readonly string[]
): string | null => {
  const name = value.trim();
  const error = nameError(name, true, t);
  if (error) return error;
  if (RESERVED_FIELDS.has(name.toLowerCase()))
    return t("aidpKnowledge.validation.reserved");
  if (otherNames.includes(name))
    return t("aidpKnowledge.validation.duplicateField");
  return null;
};

// Compare decimal values before and after JSON's number conversion. Ignore
// insignificant zeros and notation differences (e.g. 1.20e2 and 120).
function decimalParts(text: string) {
  const [mantissa, exponent] = text
    .toLowerCase()
    .replace(/^[+-]/, "")
    .split("e");
  const [whole, fraction = ""] = mantissa.split(".");
  const digits = (whole + fraction).replace(/^0+/, "");
  if (!digits) return "0";
  let end = digits.length;
  while (digits[end - 1] === "0") end--;
  return (
    digits.slice(0, end) +
    "e" +
    (digits.length - fraction.length + Number(exponent ?? 0))
  );
}

export const METADATA_VALUE_MAX_BYTES = 256;
export const metadataTextTooLong = (value: string) =>
  utf8ByteLength(value.trim()) > METADATA_VALUE_MAX_BYTES;

export function numericInputError(
  value: string,
  kind: "action" | "metadata" | "property" = "action"
) {
  const text = value.trim();
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(text))
    return "aidpKnowledge.validation.number";
  const parsed = Number(text);
  if (!Number.isFinite(parsed)) return "aidpKnowledge.validation.numberRange";
  if (kind === "property") return null;
  if (
    kind === "metadata" &&
    Number.isInteger(parsed) &&
    !Number.isSafeInteger(parsed)
  )
    return "aidpKnowledge.validation.integerRange";
  if (decimalParts(text) !== decimalParts(String(parsed)))
    return "aidpKnowledge.validation.numberPrecision";
  return null;
}
