// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type {
  AidpGraphAliasTriple,
  AidpGraphTerminologyTriple,
  AidpGraphTripleItem,
  AidpGraphTripleType,
} from "@/ext_components/aidp/shared/types/graph";

/** AIDP accepts at most 1500 triples for an existing graph; apply the stricter cap. */
export const GRAPH_IMPORT_MAX_ITEMS = 1500;

export type GraphImportErrorCode =
  | "invalidJson"
  | "shape"
  | "missingType"
  | "unsupportedType"
  | "emptyItems"
  | "missingField"
  | "selfLoop"
  | "tooMany";

export interface GraphImportError {
  code: GraphImportErrorCode;
  /** 1-based item position across all batches; absent for file-level errors. */
  index?: number;
  field?: string;
  detail?: string;
  max?: number;
}

export interface GraphImportBatch {
  type: AidpGraphTripleType;
  items: AidpGraphTripleItem[];
}

export interface GraphImportParseResult {
  batches: GraphImportBatch[];
  itemCount: number;
  errors: GraphImportError[];
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  Boolean(value) && typeof value === "object" && !Array.isArray(value);

const text = (value: unknown): string =>
  typeof value === "string" ? value.trim() : "";

const pushMissing = (
  errors: GraphImportError[],
  index: number,
  field: string
) => {
  errors.push({ code: "missingField", index, field });
};

const parseTerminologyItem = (
  raw: unknown,
  index: number,
  errors: GraphImportError[]
): AidpGraphTerminologyTriple | null => {
  if (!isObject(raw)) {
    errors.push({ code: "shape", index });
    return null;
  }
  const source = isObject(raw.source) ? raw.source : {};
  const target = isObject(raw.target) ? raw.target : {};
  const sourceTerm = text(source.term);
  const targetTerm = text(target.term);
  const relation = text(raw.relation);
  let valid = true;
  if (!sourceTerm) {
    pushMissing(errors, index, "source.term");
    valid = false;
  }
  if (!relation) {
    pushMissing(errors, index, "relation");
    valid = false;
  }
  if (!targetTerm) {
    pushMissing(errors, index, "target.term");
    valid = false;
  }
  if (!valid) return null;
  if (sourceTerm === targetTerm) {
    errors.push({ code: "selfLoop", index });
    return null;
  }
  const item: AidpGraphTerminologyTriple = {
    source: { term: sourceTerm },
    relation,
    target: { term: targetTerm },
  };
  const sourceCode = text(source.term_code);
  const targetCode = text(target.term_code);
  const groupId = text(raw.group_id);
  if (sourceCode) item.source.term_code = sourceCode;
  if (targetCode) item.target.term_code = targetCode;
  if (groupId) item.group_id = groupId;
  return item;
};

const parseAliasItem = (
  raw: unknown,
  index: number,
  errors: GraphImportError[]
): AidpGraphAliasTriple | null => {
  if (!isObject(raw)) {
    errors.push({ code: "shape", index });
    return null;
  }
  const source = isObject(raw.source) ? raw.source : {};
  const target = isObject(raw.target) ? raw.target : {};
  const standard = text(source.term);
  const alias = text(target.alias);
  let valid = true;
  if (!standard) {
    pushMissing(errors, index, "source.term");
    valid = false;
  }
  if (!alias) {
    pushMissing(errors, index, "target.alias");
    valid = false;
  }
  if (!valid) return null;
  if (standard === alias) {
    errors.push({ code: "selfLoop", index });
    return null;
  }
  const item: AidpGraphAliasTriple = {
    source: { term: standard },
    target: { alias },
  };
  const code = text(source.term_code);
  const groupId = text(raw.group_id);
  if (code) item.source.term_code = code;
  if (groupId) item.group_id = groupId;
  return item;
};

/**
 * Parse the JSON file selected in the graph-management import dialog.
 *
 * Accepted shapes mirror the AIDP `add_triples` body minus `kds_id`:
 * `{type, items}` or an array of such batches. The file is parsed entirely in
 * the browser; no JSON upload endpoint exists upstream.
 */
export const parseGraphImportJson = (
  content: string
): GraphImportParseResult => {
  let parsed: unknown;
  try {
    parsed = JSON.parse(content);
  } catch {
    return {
      batches: [],
      itemCount: 0,
      errors: [{ code: "invalidJson" }],
    };
  }

  const rawBatches = Array.isArray(parsed) ? parsed : [parsed];
  const batches: GraphImportBatch[] = [];
  const errors: GraphImportError[] = [];
  let itemCount = 0;

  rawBatches.forEach((rawBatch) => {
    if (!isObject(rawBatch)) {
      errors.push({ code: "shape" });
      return;
    }
    const type = text(rawBatch.type);
    if (!type) {
      errors.push({ code: "missingType" });
      return;
    }
    if (type !== "terminology" && type !== "alias") {
      errors.push({ code: "unsupportedType", detail: type });
      return;
    }
    if (!Array.isArray(rawBatch.items) || rawBatch.items.length === 0) {
      errors.push({ code: "emptyItems", detail: type });
      return;
    }

    const items: AidpGraphTripleItem[] = [];
    rawBatch.items.forEach((rawItem) => {
      itemCount += 1;
      const index = itemCount;
      const item =
        type === "terminology"
          ? parseTerminologyItem(rawItem, index, errors)
          : parseAliasItem(rawItem, index, errors);
      if (item) items.push(item);
    });
    if (items.length > 0) batches.push({ type, items });
  });

  if (itemCount > GRAPH_IMPORT_MAX_ITEMS) {
    errors.push({ code: "tooMany", max: GRAPH_IMPORT_MAX_ITEMS });
  }

  return { batches, itemCount, errors };
};

/** Downloadable template; both supported triple types are shown. */
export const buildGraphImportTemplate = (): string =>
  JSON.stringify(
    [
      {
        type: "terminology",
        items: [
          {
            source: { term: "示例事项", term_code: "" },
            relation: "办理部门",
            target: { term: "示例部门", term_code: "" },
            group_id: "",
          },
        ],
      },
      {
        type: "alias",
        items: [
          {
            source: { term: "示例标准术语" },
            target: { alias: "示例别名" },
          },
        ],
      },
    ],
    null,
    2
  );
