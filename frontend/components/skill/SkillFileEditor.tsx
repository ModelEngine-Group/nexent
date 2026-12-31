// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

export function useFileChanges(savedRevision = 0) {
  const [originals, setOriginals] = useState(new Map<string, string>());
  const [revision, setRevision] = useState(savedRevision);
  if (revision !== savedRevision) {
    setRevision(savedRevision);
    setOriginals(new Map());
  }
  const markChange = (path: string, before: string, after: string) => {
    const original = originals.get(path) ?? before;
    if (after === original || !originals.has(path)) {
      const next = new Map(originals);
      if (after === original) next.delete(path);
      else next.set(path, original);
      setOriginals(next);
    }
  };
  return { originals, markChange, saved: () => setOriginals(new Map()) };
}

export default function SkillFileEditor({
  content,
  onChange,
  onSave,
  disabled = false,
}: {
  content: string;
  onChange: (text: string) => void;
  onSave: () => void;
  disabled?: boolean;
}) {
  const { t } = useTranslation("common");
  const gutter = useRef<HTMLPreElement>(null);
  const count = content.split("\n").length;
  const numbers = useMemo(
    () => Array.from({ length: count }, (_, i) => i + 1).join("\n"),
    [count]
  );
  return (
    <div className="flex h-full min-h-0 min-w-0 flex-1 overflow-hidden bg-background font-mono text-body-1 leading-5 text-foreground">
      <div
        className="shrink-0 select-none overflow-hidden px-3 text-right text-muted-foreground"
        aria-hidden
      >
        <pre ref={gutter} className="py-2 leading-5">
          {numbers}
        </pre>
      </div>
      <textarea
        aria-label={t("skillCreation.fileContent")}
        className="min-h-0 min-w-0 flex-1 resize-none overflow-auto border-0 bg-transparent py-2 pr-4 font-mono text-body-1 leading-5 outline-none"
        spellCheck={false}
        wrap="off"
        readOnly={disabled}
        value={content}
        onScroll={({ currentTarget }) => {
          if (gutter.current)
            gutter.current.style.transform = `translateY(-${currentTarget.scrollTop}px)`;
        }}
        onKeyDown={(event) => {
          if (
            !(event.ctrlKey || event.metaKey) ||
            event.key.toLowerCase() !== "s" ||
            event.altKey ||
            event.shiftKey
          )
            return;
          event.preventDefault();
          event.stopPropagation();
          if (!disabled && !event.repeat && !event.nativeEvent.isComposing)
            onSave();
        }}
        onChange={(event) => {
          if (!disabled) onChange(event.target.value);
        }}
      />
    </div>
  );
}
