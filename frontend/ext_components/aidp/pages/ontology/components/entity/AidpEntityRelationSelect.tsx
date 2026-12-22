// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { DownOutlined } from "@ant-design/icons";
import { Select, Tooltip } from "antd";

import { aidpTextTooltipStyles } from "@/ext_components/aidp/shared/components/AidpOverflowText";
import { useAidpEntityOptions } from "@/ext_components/aidp/shared/hooks/useAidpEntityOptions";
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
  const { pages, clearSearch, selectProps } = useAidpEntityOptions(
    domainId,
    "aidpKnowledge.ontologyEntitySearchEmpty"
  );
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

  const options = useMemo(() => {
    const unique = new Map<string, EntityOption>();
    for (const page of pages) {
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
  }, [pages, entity, excludeId]);

  return (
    <Select<EntityOption[]>
      {...fieldProps}
      mode="multiple"
      labelInValue
      allowClear
      maxCount={maxCount}
      className="group/relation"
      styles={{ suffix: { opacity: 1, pointerEvents: "none" } }}
      suffix={
        <span className="inline-flex items-center gap-2">
          <span
            aria-live="polite"
            className={
              value.length >= maxCount ? "text-amber-700" : "text-gray-500"
            }
          >
            {value.length}/{maxCount}
          </span>
          <DownOutlined
            className={
              value.length
                ? "group-hover/relation:invisible group-focus-within/relation:invisible"
                : undefined
            }
          />
        </span>
      }
      maxTagCount={2}
      maxTagTextLength={12}
      maxTagPlaceholder={(omitted) => (
        <Tooltip
          styles={aidpTextTooltipStyles}
          title={omitted.map((item) => item.label).join("、")}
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
      {...selectProps}
      options={options}
    />
  );
}
