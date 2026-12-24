// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import GroupedTagFilter from "./GroupedTagFilter";
import { useTranslation } from "react-i18next";

export interface RepositoryTagStat {
  tag: string;
  count: number;
}

interface RepositoryTagFilterProps {
  value?: string;
  tags: RepositoryTagStat[];
  onChange: (value?: string) => void;
}

export default function RepositoryTagFilter({
  value,
  tags,
  onChange,
}: RepositoryTagFilterProps) {
  const { t } = useTranslation("common");
  const labels = tags.map((item) => item.tag);
  if (value && !labels.includes(value)) labels.unshift(value);
  return (
    <GroupedTagFilter
      label={t("repository.groupedTagFilter.button")}
      title={t("resourceCenter.tags")}
      definitions={[]}
      flatTags={labels}
      value={
        value ? [{ definition_id: 0, value_ids: [labels.indexOf(value)] }] : []
      }
      onChange={(next) =>
        onChange(next.length ? labels[next[0].value_ids[0]] : undefined)
      }
    />
  );
}
