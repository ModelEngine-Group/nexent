// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useMemo, useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Select, Spin, Button } from "antd";
import { ChevronDown } from "lucide-react";
import { useTranslation } from "react-i18next";
import { trajectoryService } from "@/services/trajectoryService";
import type {
  DirectoryOption,
  TrajectoryFacet,
  TrajectoryFilters,
} from "@/types/trajectory";

type DirectoryFilterProps = { filters: TrajectoryFilters } & (
  | {
      facet: Exclude<TrajectoryFacet, "models">;
      value?: string;
      onChange: (option?: DirectoryOption) => void;
    }
  | {
      facet: "models";
      value?: string[];
      onChange: (models: string[]) => void;
    }
);

export function DirectoryFilter({
  facet,
  filters,
  value,
  onChange,
}: DirectoryFilterProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [keyword, setKeyword] = useState("");
  const [recent, setRecent] = useState<DirectoryOption[]>([]);
  useEffect(() => {
    const timer = setTimeout(() => setKeyword(search.trim()), 300);
    return () => clearTimeout(timer);
  }, [search]);
  const query = useInfiniteQuery({
    queryKey: ["trajectory-facet", facet, filters, keyword],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      trajectoryService.facets(facet, filters, keyword, pageParam, signal),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: open && search.trim() === keyword,
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    maxPages: 10,
  });
  const options = useMemo(() => {
    const items = [
      ...(!keyword ? recent : []),
      ...(query.data?.pages.flatMap((page) => page.items) ?? []),
    ];
    return [
      ...new Map(
        items.map((option) => [
          facet === "models"
            ? option.id
            : JSON.stringify([option.tenant_id, option.id]),
          option,
        ])
      ).values(),
    ];
  }, [facet, keyword, recent, query.data]);
  const selected = options.find((option) => option.id === value);
  const displayName = (option: DirectoryOption) =>
    facet === "models"
      ? option.name || option.id
      : option.name && option.name !== option.id
        ? option.name
        : t("trajectory.unnamedOption");
  const searching = search.trim() !== keyword;
  const loading = query.isFetching || searching;
  const fullWidthAction = ["users", "agents", "conversations"].includes(facet);
  const hasMore = query.hasNextPage && !searching && !query.isError;
  return (
    <Select
      className="trajectory-directory"
      mode={facet === "models" ? "multiple" : undefined}
      maxTagCount={facet === "models" ? 1 : undefined}
      maxTagTextLength={facet === "models" ? 24 : undefined}
      style={facet === "models" ? { width: "min(300px, 75vw)" } : undefined}
      getPopupContainer={
        facet === "models" ? (trigger) => trigger.parentElement! : undefined
      }
      aria-label={t(`trajectory.${facet}`)}
      placeholder={t(`trajectory.all.${facet}`)}
      allowClear
      showSearch={{
        filterOption: false,
        onSearch: setSearch,
        searchValue: search,
      }}
      value={
        facet === "models"
          ? (value ?? []).map((id) => ({ value: id, label: id }))
          : value
            ? {
                value: selected
                  ? JSON.stringify([selected.tenant_id, selected.id])
                  : value,
                label: selected
                  ? displayName(selected)
                  : t("trajectory.unnamedOption"),
              }
            : undefined
      }
      labelInValue
      onOpenChange={setOpen}
      onChange={(entry) => {
        setSearch("");
        setKeyword("");
        if (facet === "models") {
          onChange(Array.isArray(entry) ? entry.map((item) => item.value) : []);
          return;
        }
        if (Array.isArray(entry)) return;
        const option = options.find(
          (item) => JSON.stringify([item.tenant_id, item.id]) === entry?.value
        );
        if (option)
          setRecent((previous) =>
            [
              option,
              ...previous.filter(
                (item) =>
                  item.id !== option.id || item.tenant_id !== option.tenant_id
              ),
            ].slice(0, 5)
          );
        onChange(option);
      }}
      options={options.map((option) => ({
        value:
          facet === "models"
            ? option.id
            : JSON.stringify([option.tenant_id, option.id]),
        label: (
          <div className="py-1">
            <div>{displayName(option)}</div>
            {facet !== "users" &&
              option.tenant_name &&
              option.tenant_name !== option.tenant_id && (
                <div className="text-xs text-gray-500">
                  {option.tenant_name}
                </div>
              )}
          </div>
        ),
      }))}
      notFoundContent={
        loading ? (
          <Spin size="small" />
        ) : query.isError ? (
          <Button onClick={() => void query.refetch()}>
            {t("trajectory.retry")}
          </Button>
        ) : (
          t("trajectory.noOptions")
        )
      }
      popupRender={(menu) => (
        <>
          {menu}
          {hasMore && (
            <div
              className={
                fullWidthAction
                  ? "border-t border-[var(--color-border-separator)] py-1"
                  : undefined
              }
              onMouseDown={(event) => event.preventDefault()}
            >
              <Button
                type={fullWidthAction ? "link" : "default"}
                block={fullWidthAction}
                icon={fullWidthAction && <ChevronDown size={16} aria-hidden />}
                iconPlacement="end"
                loading={query.isFetchingNextPage}
                onClick={() =>
                  void query.fetchNextPage({ cancelRefetch: false })
                }
              >
                {t("trajectory.loadMore")}
              </Button>
            </div>
          )}
          {query.isError && options.length > 0 && (
            <Button onClick={() => void query.refetch()}>
              {t("trajectory.retry")}
            </Button>
          )}
        </>
      )}
      onPopupScroll={(event) => {
        const target = event.currentTarget;
        if (
          target.scrollTop + target.clientHeight >= target.scrollHeight - 24 &&
          hasMore &&
          !query.isFetching
        )
          void query.fetchNextPage();
      }}
      loading={loading && open}
    />
  );
}
