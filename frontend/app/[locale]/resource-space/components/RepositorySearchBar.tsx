// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Input } from "antd";
import { Search } from "lucide-react";
import { useRef, useState, type ReactNode } from "react";

interface RepositorySearchInputProps {
  value: string;
  placeholder: string;
  onChange: (value: string) => void;
  className: string;
  prefix: ReactNode;
}

export function RepositorySearchInput({
  value,
  onChange,
  ...inputProps
}: RepositorySearchInputProps) {
  const compositionStart = useRef<string | null>(null);
  const [draft, setDraft] = useState<string | null>(null);

  // Keep the latest edit visible until the URL reflects it.
  if (draft === value) setDraft(null);

  return (
    <Input
      {...inputProps}
      allowClear
      value={draft ?? value}
      onCompositionStart={(event) => {
        compositionStart.current = event.currentTarget.value;
      }}
      onCompositionEnd={(event) => {
        const text = event.currentTarget.value;
        const initial = compositionStart.current;
        compositionStart.current = null;
        setDraft(text);
        if (text !== initial) onChange(text);
      }}
      onChange={(event) => {
        const text = event.target.value;
        setDraft(text);
        if (compositionStart.current === null) onChange(text);
      }}
    />
  );
}

export default function RepositorySearchBar({
  value,
  placeholder,
  onChange,
  filter,
  children,
  repository = true,
  legacyInputClassName = "rounded-xl",
  filterAutoWidth = false,
}: {
  value: string;
  placeholder: string;
  onChange: (value: string) => void;
  filter?: ReactNode;
  children?: ReactNode;
  repository?: boolean;
  legacyInputClassName?: string;
  /**
   * Size the filter slot to its content (e.g. a popover trigger button)
   * instead of a fixed-width select column.
   */
  filterAutoWidth?: boolean;
}) {
  const input = (
    <RepositorySearchInput
      value={value}
      onChange={onChange}
      placeholder={placeholder}
      prefix={<Search className="size-4 text-muted-foreground" aria-hidden />}
      className={
        repository
          ? "h-8 w-full min-w-0 gap-1 rounded px-3 text-body-2"
          : legacyInputClassName
      }
    />
  );

  return repository ? (
    <div className="flex shrink-0 flex-wrap items-center gap-2">
      <div className="flex w-full min-w-0 max-w-[1104px] flex-col items-stretch gap-2 sm:flex-row sm:items-center">
        <div className="w-full min-w-0 max-w-[800px] sm:flex-1">{input}</div>
        {filter && (
          <div
            className={
              filterAutoWidth
                ? "shrink-0"
                : "w-full min-w-0 [&>*]:w-full sm:w-[27%] sm:max-w-[296px]"
            }
          >
            {filter}
          </div>
        )}
      </div>
      {children}
    </div>
  ) : (
    <div className="flex items-center gap-3">
      <div className="min-w-0 flex-1">{input}</div>
      {filter}
      {children}
    </div>
  );
}
