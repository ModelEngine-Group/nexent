// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useState, type ReactElement, type UIEvent } from "react";
import { useTranslation } from "react-i18next";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Button, Spin } from "antd";

import aidpOntologyService from "../services/aidpOntologyService";
import { useAidpQueryScope } from "./useAidpQueryScope";

export function useAidpEntityOptions(
  domainId: string | number | null | undefined,
  emptyKey: string
) {
  const { t } = useTranslation();
  const scope = useAidpQueryScope();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [keyword, setKeyword] = useState("");
  useEffect(() => {
    if (search.trim() === keyword) return;
    const timer = window.setTimeout(() => setKeyword(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search, keyword]);

  const searching = search.trim() !== keyword;
  const query = useInfiniteQuery({
    queryKey: [
      ...scope.key,
      "ontology-entities",
      String(domainId),
      "options",
      keyword,
    ],
    enabled: scope.enabled && domainId != null && open && !searching,
    initialPageParam: 1,
    queryFn: ({ pageParam, signal }) =>
      aidpOntologyService.listEntities(
        String(domainId),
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

  const clearSearch = () => {
    setSearch("");
    setKeyword("");
  };
  const loading = searching || query.isLoading || query.isRefetching;
  const loadMore = () => {
    if (!searching && query.hasNextPage && !query.isFetching) {
      void query.fetchNextPage({ cancelRefetch: false });
    }
  };

  return {
    pages: loading || query.isRefetchError ? [] : (query.data?.pages ?? []),
    clearSearch,
    selectProps: {
      showSearch: {
        filterOption: false as const,
        searchValue: search,
        onSearch: (value: string) => setSearch(value.slice(0, 128)),
      },
      onOpenChange: (visible: boolean) => {
        setOpen(visible);
        if (!visible) clearSearch();
      },
      loading: loading || query.isFetchingNextPage,
      notFoundContent: loading ? (
        <Spin size="small" />
      ) : query.isError ? (
        t("aidpKnowledge.ontologyEntityLoadFailed")
      ) : (
        t(emptyKey)
      ),
      onPopupScroll: ({ currentTarget }: UIEvent<HTMLElement>) => {
        if (
          currentTarget.scrollTop + currentTarget.clientHeight >=
            currentTarget.scrollHeight - 32 &&
          !query.isError
        )
          loadMore();
      },
      popupRender: (menu: ReactElement) => (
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
      ),
    },
  };
}
