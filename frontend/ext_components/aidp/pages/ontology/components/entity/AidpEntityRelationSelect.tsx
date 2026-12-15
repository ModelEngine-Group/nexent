// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Button, Select, Spin, Tooltip } from "antd";

import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import aidpOntologyService from "@/ext_components/aidp/shared/services/aidpOntologyService";
import type {
  AidpOntologyEntity,
  AidpOntologyRelationEndpoint,
} from "@/ext_components/aidp/shared/types/ontology";
import {
  aidpRelationId,
  aidpRelationName,
} from "@/ext_components/aidp/shared/utils/aidpRelationDisplay";

interface RelationSelectProps {
  domainId: string;
  entity: AidpOntologyEntity | null;
  initialRelations?: AidpOntologyRelationEndpoint[];
  excludeId?: string | null;
  maxCount: number;
  value?: string[];
  onChange?: (ids: string[]) => void;
  id?: string;
}

interface EntityOption {
  value: string;
  label: string;
}

export default function AidpEntityRelationSelect({
  domainId,
  entity,
  initialRelations,
  excludeId,
  maxCount,
  value = [],
  onChange,
  ...fieldProps
}: RelationSelectProps) {
  const { t } = useTranslation();
  const scope = useAidpQueryScope();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [keyword, setKeyword] = useState("");
  // Form values stay as ids. Keep only the selected labels across searches.
  const [labels, setLabels] = useState(
    () =>
      new Map(
        (initialRelations ?? []).map((item) => [
          aidpRelationId(item),
          aidpRelationName(item),
        ])
      )
  );

  useEffect(() => {
    const timer = window.setTimeout(() => setKeyword(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  const searching = search.trim() !== keyword;
  const query = useInfiniteQuery({
    queryKey: [...scope.key, "ontology-entity-options", domainId, keyword],
    enabled: scope.enabled && open && !searching,
    initialPageParam: 1,
    queryFn: ({ pageParam, signal }) =>
      aidpOntologyService.listEntities(
        domainId,
        pageParam,
        20,
        keyword || undefined,
        "entity",
        signal
      ),
    getNextPageParam: (last, _pages, page) =>
      last.has_more && last.value.length > 0 ? page + 1 : undefined,
    staleTime: 30_000,
    retry: false,
  });

  const options = useMemo(() => {
    const unique = new Map<string, EntityOption>();
    for (const page of query.data?.pages ?? []) {
      for (const item of page.value) {
        const id = aidpRelationId(item.entity_id);
        if (
          !id ||
          item.kind === "type" ||
          id === excludeId ||
          id === entity?.entity_id ||
          item.api_name === entity?.api_name
        )
          continue;
        unique.set(id, {
          value: id,
          label: item.display_name || item.api_name,
        });
      }
    }
    return Array.from(unique.values());
  }, [query.data, entity, excludeId]);

  const clearSearch = () => {
    setSearch("");
    setKeyword("");
  };
  const loading = searching || query.isLoading;
  const loadMore = () => {
    if (!searching && query.hasNextPage && !query.isFetching) {
      void query.fetchNextPage({ cancelRefetch: false });
    }
  };

  return (
    <Select<EntityOption[]>
      {...fieldProps}
      mode="multiple"
      labelInValue
      allowClear
      maxCount={maxCount}
      maxTagCount={2}
      maxTagTextLength={12}
      maxTagPlaceholder={(omitted) => (
        <Tooltip
          title={
            <div className="max-h-48 overflow-auto">
              {omitted.map((item) => item.label).join("、")}
            </div>
          }
        >
          <span>+{omitted.length}</span>
        </Tooltip>
      )}
      placeholder={t("aidpKnowledge.ontologyEntityRelationSearch")}
      value={value.map((id) => ({ value: id, label: labels.get(id) ?? id }))}
      onChange={(selected) => {
        setLabels(new Map(selected.map((item) => [item.value, item.label])));
        onChange?.(selected.map((item) => item.value));
        clearSearch();
      }}
      showSearch={{
        filterOption: false,
        searchValue: search,
        onSearch: setSearch,
      }}
      onOpenChange={(visible) => {
        setOpen(visible);
        if (!visible) clearSearch();
      }}
      options={searching ? [] : options}
      loading={loading || query.isFetchingNextPage}
      notFoundContent={
        loading ? (
          <Spin size="small" />
        ) : query.isError ? (
          t("aidpKnowledge.ontologyEntityLoadFailed")
        ) : (
          t("aidpKnowledge.ontologyEntitySearchEmpty")
        )
      }
      onPopupScroll={({ currentTarget }) => {
        if (
          currentTarget.scrollTop + currentTarget.clientHeight >=
            currentTarget.scrollHeight - 32 &&
          !query.isError
        )
          loadMore();
      }}
      popupRender={(menu) => (
        <>
          {menu}
          {!loading && (query.hasNextPage || query.isError) && (
            <Button
              type="link"
              block
              loading={query.isFetching}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() =>
                query.isError && !query.isFetchNextPageError
                  ? void query.refetch()
                  : loadMore()
              }
            >
              {query.isError
                ? t("common.retry")
                : t("aidpKnowledge.ontologyEntityLoadMore")}
            </Button>
          )}
        </>
      )}
    />
  );
}
