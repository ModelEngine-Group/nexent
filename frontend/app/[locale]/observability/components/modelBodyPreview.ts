// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  IncrementalJsonObjectParser,
  getPartialJsonObjectFieldState,
  getPartialJsonObjectMeta,
} from "assistant-stream/utils";
import { parseModelBodyJson } from "./trajectoryModelBody";
import { modelInputMessage } from "./TrajectoryModelInput";
import { fieldValue, TEXT_FIELDS } from "./TrajectoryModelResult";
import {
  previewPages,
  type PreviewRow,
  type SourceRow,
} from "./modelPreviewPages";

type Path = (number | string)[];
type IsComplete = (path: Path) => boolean;

function object(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

// A leading Markdown link or a brace in ordinary prose is not a JSON body.
function structuredPrefix(text: string) {
  const body = text.trimStart();
  if (body[0] !== "{" && body[0] !== "[") return false;
  const value = body.slice(1).trimStart();
  if (!value) return true;
  if (body[0] === "{") return value[0] === '"' || value[0] === "}";
  return (
    /^[["{\]0-9-]/.test(value) ||
    ["true", "false", "null"].some(
      (keyword) => value.startsWith(keyword) || keyword.startsWith(value)
    )
  );
}

function confirmedFields(
  root: IncrementalJsonObjectParser["currentArgs"],
  json: string
): IsComplete {
  // The parser publishes a tentative boolean/null on its first letter.
  // Exclude that token until the JSON keyword has actually arrived.
  const frontier = getPartialJsonObjectMeta(root)?.partialPath ?? [];
  let pending: string | undefined;
  if (/(?:f|fa|fal|fals|t|tr|tru|n|nu|nul)$/.test(json.slice(-4))) {
    let parent: unknown = root;
    for (const key of frontier)
      parent =
        object(parent) || Array.isArray(parent)
          ? (parent as Record<string, unknown>)[key]
          : undefined;
    if (object(parent) || Array.isArray(parent)) {
      const last = Object.entries(parent).at(-1);
      if (last && (last[1] === null || typeof last[1] === "boolean"))
        pending = JSON.stringify([...frontier, last[0]]);
    }
  }
  return (path) => {
    const field = ["value", ...path];
    return (
      (!pending || JSON.stringify(field.map(String)) !== pending) &&
      getPartialJsonObjectFieldState(root, field) === "complete"
    );
  };
}

function* inputRows(
  value: unknown,
  finished: boolean,
  closed: IsComplete
): Generator<SourceRow> {
  if (
    !object(value) ||
    (finished && (!Array.isArray(value.messages) || !value.messages.length))
  )
    return;
  for (const [name, field] of Object.entries(value)) {
    if (name !== "messages") {
      if (closed([name]))
        yield {
          key: JSON.stringify([name]),
          label: name,
          kind: "json",
          text: JSON.stringify(field),
          complete: true,
        };
      continue;
    }
    if (!Array.isArray(field)) throw new Error("Invalid messages");
    for (const [index, message] of field.entries()) {
      const path = [name, index];
      const done = closed(path);
      if (!done && !closed([...path, "role"])) continue;
      let visible = message;
      if (!done && object(message) && Array.isArray(message.content)) {
        // An open text part may have a type but no decoded text yet.
        visible = {
          ...message,
          content: message.content.filter((part, partIndex) => {
            const partPath = [...path, "content", partIndex];
            if (closed(partPath)) return true;
            return (
              object(part) &&
              closed([...partPath, "type"]) &&
              typeof part.text === "string"
            );
          }),
        };
      }
      const row = modelInputMessage(visible, index);
      if (!row) {
        if (done) throw new Error("Invalid message");
        continue;
      }
      if (row.content || row.nonTextParts || row.toolCalls || done)
        yield {
          key: JSON.stringify(path),
          label: row.label,
          kind: "markdown",
          text: row.content,
          complete: closed([...path, "content"]),
          nonTextParts: row.nonTextParts,
          toolCalls: row.toolCalls,
        };
    }
  }
}

function* resultRows(
  value: unknown,
  slot: string,
  closed: IsComplete
): Generator<SourceRow> {
  function* field(
    name: string,
    entry: unknown,
    path: Path,
    label = name
  ): Generator<SourceRow> {
    if (entry == null && !path.length) return;
    const complete = closed(path);
    if (!complete && !TEXT_FIELDS.has(name)) return;
    const body = fieldValue(name, entry);
    if (!complete && body.kind !== "markdown") return;
    yield { key: JSON.stringify(path), label, ...body, complete };
  }
  if (!object(value)) {
    if (value !== undefined && (typeof value !== "string" || value.trim()))
      yield* field(slot === "output" ? "content" : "reasoning", value, []);
    return;
  }
  for (const [name, entry] of Object.entries(value)) {
    if (name !== "choices" || !Array.isArray(entry) || !entry.length) {
      yield* field(name, entry, [name]);
      continue;
    }
    for (const [index, choice] of entry.entries()) {
      const path = [name, index];
      const label = (key: string) =>
        entry.length > 1 ? `${index + 1}. ${key}` : key;
      if (!object(choice) || !Object.keys(choice).length) {
        yield* field("choice", choice, path, label("choice"));
        continue;
      }
      for (const [key, item] of Object.entries(choice)) {
        if (
          (key === "message" || key === "delta") &&
          object(item) &&
          Object.keys(item).length > 0
        ) {
          for (const [inner, part] of Object.entries(item))
            yield* field(inner, part, [...path, key, inner], label(inner));
        } else yield* field(key, item, [...path, key], label(key));
      }
    }
  }
}

export class ModelBodyPreview {
  private source = "";
  private outer: IncrementalJsonObjectParser | undefined;
  private inner: IncrementalJsonObjectParser | undefined;
  private innerLength = 0;
  private pages: PreviewRow[][] = [];

  constructor(private readonly slot: string) {}

  append(delta: string, complete: boolean) {
    this.source += delta;
    try {
      let value: unknown = this.source;
      let closed: IsComplete = () => complete;
      if (complete) {
        try {
          value = parseModelBodyJson(this.source);
        } catch {
          // Historical model results can be bare Markdown, including links.
          value = this.slot === "input" ? undefined : this.source;
        }
      } else if (
        this.source.trimStart().startsWith('"') ||
        structuredPrefix(this.source)
      ) {
        this.outer ??= IncrementalJsonObjectParser.from('{"value":');
        this.outer = this.outer.append(delta);
        let root = this.outer.currentArgs;
        let json = this.source;
        value = root.value;
        if (typeof value === "string" && structuredPrefix(value)) {
          this.inner ??= IncrementalJsonObjectParser.from('{"value":');
          this.inner = this.inner.append(value.slice(this.innerLength));
          this.innerLength = value.length;
          json = value;
          root = this.inner.currentArgs;
          value = root.value;
        }
        closed = confirmedFields(root, json);
      }
      const rows =
        this.slot === "input"
          ? inputRows(value, complete, closed)
          : resultRows(value, this.slot, closed);
      this.pages = previewPages(rows);
    } catch {
      this.pages = [];
    } finally {
      if (complete) {
        this.outer = this.inner = undefined;
        this.source = "";
      }
    }
  }

  page(index: number): { rows: PreviewRow[]; pageCount: number } {
    return { rows: this.pages[index] ?? [], pageCount: this.pages.length };
  }
}
