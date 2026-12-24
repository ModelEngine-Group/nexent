// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Alert, Button, Spin } from "antd";
import { useTranslation } from "react-i18next";
import GroupedTagFilter from "@/components/tag/GroupedTagFilter";
import type { useResourceTagFilter } from "@/hooks/useResourceTagFilter";

type ResourceTagFilterState = ReturnType<typeof useResourceTagFilter>;

export function ResourceTagFilterControl({
  filter,
  onChange,
}: {
  filter: Pick<
    ResourceTagFilterState,
    | "definitions"
    | "predicates"
    | "setPredicates"
    | "loading"
    | "error"
    | "retry"
  > &
    Partial<Pick<ResourceTagFilterState, "filtering">>;
  onChange: () => void;
}) {
  const { t } = useTranslation("common");
  return (
    <div className="shrink-0">
      <div className="flex items-center gap-2">
        <GroupedTagFilter
          title={t("resourceCenter.tags")}
          label={t("repository.groupedTagFilter.button")}
          definitions={filter.definitions}
          value={filter.predicates}
          onChange={(value) => {
            filter.setPredicates(value);
            onChange();
          }}
        />
        {(filter.loading || filter.filtering) && <Spin size="small" />}
      </div>
      {filter.error && (
        <Alert
          className="mt-2 max-w-72"
          type="error"
          title={filter.error}
          action={
            <Button size="small" onClick={filter.retry}>
              {t("common.retry", "重试")}
            </Button>
          }
        />
      )}
    </div>
  );
}
