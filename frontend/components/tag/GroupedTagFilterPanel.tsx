// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Button, Checkbox, Input } from "antd";
import { ChevronRight, Search } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getTagDefinitionDisplayName,
  getTagValueDisplayName,
} from "@/lib/systemTagLabels";
import type {
  TagAssignmentValue,
  TagDefinition,
  TagResourcePredicate,
} from "@/types/tagManagement";

interface GroupedTagFilterPanelProps {
  definitions: TagDefinition[];
  assignedTags?: TagAssignmentValue[];
  predicates: TagResourcePredicate[];
  counts: Map<number, number> | null;
  onChange: (predicates: TagResourcePredicate[]) => void;
}

export default function GroupedTagFilterPanel({
  definitions,
  assignedTags = [],
  predicates,
  counts,
  onChange,
}: GroupedTagFilterPanelProps) {
  const { t } = useTranslation("common");
  const [search, setSearch] = useState("");
  const [activeId, setActiveId] = useState<number | null>(null);
  const keyword = search.trim().toLocaleLowerCase();
  const matches = (label: string) =>
    label.toLocaleLowerCase().includes(keyword);
  const selected = new Map(
    predicates.map(({ definition_id, value_ids }) => [definition_id, value_ids])
  );
  const groupsById = new Map(
    definitions
      .filter(({ status }) => status === "active")
      .map((definition) => {
        const label = getTagDefinitionDisplayName(
          definition.definition_key,
          definition.definition_name,
          t
        );
        const standalone = definition.selection_mode === "no_value";
        const values = new Map(
          (definition.values ?? [])
            .filter(({ status }) => status === "active")
            .map((value) => [
              value.value_id,
              standalone
                ? label
                : getTagValueDisplayName(
                    definition.definition_key,
                    value.display_value,
                    t
                  ),
            ])
        );
        return [definition.definition_id, { label, standalone, values }];
      })
  );
  for (const tag of assignedTags) {
    let group = groupsById.get(tag.definition_id);
    if (!group) {
      group = {
        label: getTagDefinitionDisplayName(
          tag.definition_key,
          tag.definition_name,
          t
        ),
        standalone: tag.selection_mode === "no_value",
        values: new Map<number, string>(),
      };
      groupsById.set(tag.definition_id, group);
    }
    if (!group.values.has(tag.value_id)) {
      group.values.set(
        tag.value_id,
        group.standalone
          ? group.label
          : getTagValueDisplayName(tag.definition_key, tag.display_value, t)
      );
    }
  }
  const groups = Array.from(
    groupsById,
    ([id, { label, standalone, values }]) => ({
      id,
      label,
      standalone,
      total: values.size,
      values: Array.from(values, ([id, label]) => ({ id, label })).filter(
        (value) => matches(label) || matches(value.label)
      ),
    })
  ).filter(({ values }) => values.length > 0);
  const dimensions = groups.filter(({ standalone }) => !standalone);
  const active = dimensions.find(({ id }) => id === activeId) ?? dimensions[0];
  const standalone = groups.filter((group) => group.standalone);

  const choice = (definitionId: number, valueId: number, label: string) => {
    const valueIds = selected.get(definitionId) ?? [];
    return (
      <Checkbox
        key={valueId}
        className="!m-0 !flex items-center [&>span:last-child]:min-w-0 [&>span:last-child]:flex-1"
        checked={valueIds.includes(valueId)}
        onChange={({ target }) => {
          const remaining = predicates.filter(
            (predicate) => predicate.definition_id !== definitionId
          );
          const nextIds = target.checked
            ? [...valueIds, valueId]
            : valueIds.filter((id) => id !== valueId);
          onChange(
            nextIds.length
              ? [
                  ...remaining,
                  { definition_id: definitionId, value_ids: nextIds },
                ]
              : remaining
          );
        }}
      >
        <span className="flex items-center justify-between gap-2">
          <span className="truncate" title={label}>
            {label}
          </span>
          {counts && (
            <span
              aria-hidden
              className="shrink-0 tabular-nums text-[var(--color-text-secondary)]"
            >
              {counts.get(valueId) ?? 0}
            </span>
          )}
        </span>
      </Checkbox>
    );
  };

  return (
    <>
      <div className="px-3 pb-3">
        <Input
          aria-label={t("tagManagement.groupedFilter.search")}
          placeholder={t("tagManagement.groupedFilter.search")}
          prefix={<Search size={15} aria-hidden />}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          allowClear
        />
      </div>
      {standalone.length > 0 && (
        <div className="flex max-h-24 flex-wrap items-center gap-2 overflow-auto border-t border-[var(--color-border-separator)] px-3 py-2">
          <span className="text-xs text-[var(--color-text-secondary)]">
            {t("tagManagement.groupedFilter.noValue")}
          </span>
          {standalone.map(({ id, values }) => (
            <div
              key={id}
              className="rounded-md border border-[var(--color-border-separator)] px-2 py-1"
            >
              {choice(id, values[0].id, values[0].label)}
            </div>
          ))}
        </div>
      )}
      {active && (
        <div className="grid h-64 grid-cols-[minmax(6rem,30%)_minmax(0,1fr)] border-t border-[var(--color-border-separator)]">
          <div className="overflow-auto border-r border-[var(--color-border-separator)] p-1.5">
            {dimensions.map(({ id, label, total }) => (
              <button
                key={id}
                type="button"
                aria-pressed={active.id === id}
                title={label}
                onClick={() => setActiveId(id)}
                className={`flex w-full items-center justify-between gap-1 rounded-md px-2 py-2 text-left hover:bg-[var(--color-select)] ${active.id === id ? "bg-[var(--color-select)] text-[var(--color-brand)]" : ""}`}
              >
                <span className="truncate">{label}</span>
                <span
                  aria-hidden
                  className="flex shrink-0 items-center gap-1 text-xs text-[var(--color-text-secondary)]"
                >
                  {total}
                  <ChevronRight size={13} />
                </span>
              </button>
            ))}
          </div>
          <div
            className="overflow-auto p-3"
            role="group"
            aria-label={active.label}
          >
            <h4 className="mb-2 truncate font-medium">{active.label}</h4>
            <div className="space-y-2">
              {active.values.map((value) =>
                choice(active.id, value.id, value.label)
              )}
            </div>
          </div>
        </div>
      )}
      {!groups.length && (
        <p className="border-t border-[var(--color-border-separator)] p-4 text-sm text-[var(--color-text-secondary)]">
          {t(
            keyword
              ? "tagManagement.groupedFilter.noMatches"
              : "tagManagement.empty.noActiveDefinitions"
          )}
        </p>
      )}
      <div className="flex items-center justify-between gap-2 border-t border-[var(--color-border-separator)] px-3 py-2">
        <span className="text-xs text-[var(--color-text-secondary)]">
          {t("tagManagement.groupedFilter.matchRule")}
        </span>
        <Button
          type="link"
          size="small"
          disabled={!predicates.length}
          onClick={() => onChange([])}
        >
          {t("tagManagement.groupedFilter.clearAll")}
        </Button>
      </div>
    </>
  );
}
