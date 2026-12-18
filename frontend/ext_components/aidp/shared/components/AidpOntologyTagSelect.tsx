// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Select, type SelectProps } from "antd";

import { useAidpEntityOptions } from "../hooks/useAidpEntityOptions";

interface Option {
  label: string;
  value: string;
}

interface Props<T> extends Omit<SelectProps<T, Option>, "options"> {
  domainId?: string | number | null;
}

export default function AidpOntologyTagSelect<
  T extends string | string[] = string,
>({ domainId, onChange, ...props }: Props<T>) {
  const { pages, clearSearch, selectProps } = useAidpEntityOptions(
    domainId,
    "aidpKnowledge.batchTagsEmpty"
  );
  const options = new Map<string, Option>();
  for (const page of pages) {
    for (const item of page.value) {
      const name = item.display_name?.trim();
      if (name) options.set(name, { value: name, label: name });
    }
  }
  return (
    <Select<T, Option>
      {...props}
      disabled={props.disabled || domainId == null}
      {...selectProps}
      onChange={(value, option) => {
        clearSearch();
        onChange?.(value, option);
      }}
      labelRender={({ value, label }) => label ?? String(value)}
      options={[...options.values()]}
    />
  );
}
