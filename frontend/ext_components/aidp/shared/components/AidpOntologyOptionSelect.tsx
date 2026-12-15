// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Button, Select, Spin, type SelectProps } from "antd";

import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import aidpOntologyService from "../services/aidpOntologyService";
import type { AidpMetadataFieldType } from "../types/ontology";

interface Option {
  label: string;
  value: string;
  fieldType?: AidpMetadataFieldType;
}

interface Props<T> extends Omit<SelectProps<T, Option>, "options"> {
  domainId?: string | number | null;
  kind: "metadata" | "scale" | "tag";
}

export default function AidpOntologyOptionSelect<
  T extends string | string[] = string,
>({ domainId, kind, onChange, ...props }: Props<T>) {
  const { t } = useTranslation();
  const scope = useAidpQueryScope();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [keyword, setKeyword] = useState("");
  useEffect(() => {
    const timer = window.setTimeout(() => setKeyword(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search]);
  const searching = keyword !== search.trim();
  const tags = kind === "tag";
  const query = useInfiniteQuery({
    queryKey: [
      ...scope.key,
      tags ? "ontology-entity-options" : "ontology-metadata-fields",
      String(domainId),
      kind,
      keyword,
    ],
    enabled: scope.enabled && open && domainId != null && !searching,
    initialPageParam: 1,
    queryFn: async ({
      pageParam,
      signal,
    }): Promise<{ options: Option[]; more: boolean }> => {
      if (tags) {
        const page = await aidpOntologyService.listEntities(
          String(domainId),
          pageParam,
          20,
          keyword,
          "entity",
          signal
        );
        return {
          options: page.value.map((item) => {
            const name = (item.display_name || "").trim();
            return { value: name, label: name };
          }),
          more: page.has_more && page.value.length > 0,
        };
      }
      const page = await aidpOntologyService.listMetadataFields(
        String(domainId),
        pageParam,
        10,
        keyword,
        signal,
        kind === "scale"
      );
      return {
        options: page.value.map((item) => ({
          value: "metadata_json." + item.field_name,
          label: item.field_name,
          fieldType: item.field_type,
        })),
        more: page.has_more && page.value.length > 0,
      };
    },
    getNextPageParam: (last, _pages, page) =>
      last.more ? page + 1 : undefined,
    retry: false,
    staleTime: 30000,
  });
  const options = new Map<string, Option>();
  for (const page of query.data?.pages ?? []) {
    for (const option of page.options)
      if (option.value) options.set(option.value, option);
  }
  const loading = searching || query.isLoading;
  return (
    <Select<T, Option>
      {...props}
      disabled={props.disabled || domainId == null}
      showSearch={{
        filterOption: false,
        onSearch: setSearch,
        searchValue: search,
      }}
      onOpenChange={(visible) => {
        setOpen(visible);
        if (!visible) setSearch("");
      }}
      onChange={(value, option) => {
        setSearch("");
        onChange?.(value, option);
      }}
      labelRender={({ value, label }) =>
        label ??
        (tags ? String(value) : String(value).replace(/^metadata_json\./, ""))
      }
      options={loading ? [] : [...options.values()]}
      loading={loading || query.isFetching}
      notFoundContent={
        loading ? (
          <Spin size="small" />
        ) : query.isError ? (
          t(
            tags
              ? "aidpKnowledge.ontologyEntityLoadFailed"
              : "aidpKnowledge.ontologyMetadataFieldsLoadFailed"
          )
        ) : (
          t(
            tags
              ? "aidpKnowledge.batchTagsEmpty"
              : "aidpKnowledge.ontologyMetadataTableEmpty"
          )
        )
      }
      onPopupScroll={({ currentTarget: el }) => {
        if (
          el.scrollHeight - el.scrollTop - el.clientHeight < 48 &&
          !searching &&
          query.hasNextPage &&
          !query.isFetching &&
          !query.isError
        )
          void query.fetchNextPage();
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
                void (query.hasNextPage
                  ? query.fetchNextPage()
                  : query.refetch())
              }
            >
              {t(
                query.isError
                  ? "common.retry"
                  : "aidpKnowledge.ontologyEntityLoadMore"
              )}
            </Button>
          )}
        </>
      )}
    />
  );
}
