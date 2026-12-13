// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useMemo, useState } from "react";
import { Empty, Spin } from "antd";
import { useTranslation } from "react-i18next";
import { ResourceDrawer } from "@/components/resource-picker/ResourceDrawer";
import {
  ResourceCollection,
  ResourceItem,
} from "@/components/resource-picker/ResourceItem";
import styles from "@/components/resource-picker/ResourcePickerDrawer.module.css";
import { cn } from "@/lib/utils";

export interface HaotianKnowledgeBase {
  dify_dataset_id: string;
  name: string;
}

export interface HaotianKnowledgeSet {
  name: string;
  knowledge_bases: HaotianKnowledgeBase[];
}

export default function HaotianKnowledgeSelectorModal(props: {
  isOpen: boolean;
  title?: string;
  isLoading?: boolean;
  knowledgeSets: HaotianKnowledgeSet[];
  selectedDatasetIds: string[];
  onClose: () => void;
  onConfirm: (selected: {
    datasetIds: string[];
    displayNames: string[];
  }) => void;
}) {
  const {
    isOpen,
    title,
    isLoading = false,
    knowledgeSets,
    selectedDatasetIds,
    onClose,
    onConfirm,
  } = props;
  const { t } = useTranslation("common");

  const [tempSelectedIds, setTempSelectedIds] = useState<string[]>([]);
  const [search, setSearch] = useState("");

  useEffect(() => {
    if (isOpen) setTempSelectedIds(selectedDatasetIds || []);
  }, [isOpen, selectedDatasetIds]);

  const filteredSets = useMemo(() => {
    const keyword = search.trim().toLowerCase();
    if (!keyword) return knowledgeSets;
    return knowledgeSets
      .map((set) => {
        const bases = (set.knowledge_bases || []).filter((kb) =>
          String(kb.name || "")
            .toLowerCase()
            .includes(keyword)
        );
        if (
          String(set.name || "")
            .toLowerCase()
            .includes(keyword)
        ) {
          return set;
        }
        return { ...set, knowledge_bases: bases };
      })
      .filter((set) => (set.knowledge_bases || []).length > 0);
  }, [knowledgeSets, search]);

  const idToName = useMemo(() => {
    const m = new Map<string, string>();
    for (const ks of knowledgeSets) {
      for (const kb of ks.knowledge_bases || []) {
        m.set(String(kb.dify_dataset_id), String(kb.name));
      }
    }
    return m;
  }, [knowledgeSets]);

  const toggleSelection = (id: string) => {
    setTempSelectedIds((previous) =>
      previous.includes(id)
        ? previous.filter((selectedId) => selectedId !== id)
        : [...previous, id]
    );
  };
  const selected = tempSelectedIds.map((id) => ({
    id,
    label: idToName.get(id) || id,
  }));

  return (
    <ResourceDrawer
      title={title || t("toolConfig.knowledgeBaseSelector.title.haotian")}
      open={isOpen}
      onClose={onClose}
      onConfirm={() =>
        onConfirm({
          datasetIds: tempSelectedIds,
          displayNames: selected.map(({ label }) => label).filter(Boolean),
        })
      }
      width="min(768px, 100vw)"
      bodyClassName={cn(styles.drawer, styles.knowledge)}
      searchPlaceholder={t("knowledgeBase.search.placeholder")}
      keyword={search}
      onSearch={setSearch}
      tagFilter={null}
      selected={selected}
      onRemoveSelected={toggleSelection}
      listTitle={t("resourcePicker.list.knowledge")}
    >
      {isLoading ? (
        <div className="flex justify-center py-12">
          <Spin />
        </div>
      ) : filteredSets.length === 0 ? (
        <Empty description={t("resourcePicker.empty")} />
      ) : (
        <ResourceCollection>
          {filteredSets.map((set) => (
            <div key={set.name} role="group" aria-label={set.name}>
              <h3 className="px-3 py-2 text-sm font-medium text-muted-foreground">
                {set.name}
              </h3>
              <div className="divide-y divide-border">
                {(set.knowledge_bases || []).map((kb) => {
                  const id = String(kb.dify_dataset_id);
                  return (
                    <ResourceItem
                      key={id}
                      item={{ key: id, name: kb.name || id, raw: kb }}
                      selected={tempSelectedIds.includes(id)}
                      onToggle={() => toggleSelection(id)}
                    />
                  );
                })}
              </div>
            </div>
          ))}
        </ResourceCollection>
      )}
    </ResourceDrawer>
  );
}
