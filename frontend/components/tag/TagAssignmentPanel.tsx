// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Alert, Button, Checkbox, Empty, Input, Radio, Spin } from "antd";
import { ChevronRight, Search } from "lucide-react";
import { useTranslation } from "react-i18next";

import {
  getTagDefinitionDisplayName,
  getTagValueDisplayName,
} from "@/lib/systemTagLabels";
import type { TagDefinition } from "@/types/tagManagement";

type Selection = Record<number, number[]>;

interface TagAssignmentPanelProps {
  title: string;
  description: string;
  definitions: TagDefinition[];
  activeDefinition?: TagDefinition;
  selected: Selection;
  search: string;
  onSearchChange: (value: string) => void;
  onActivate: (id: number) => void;
  onChange: (value: Selection) => void;
  canEdit: boolean;
  ready: boolean;
  loading: boolean;
  error?: string | null;
  onRetry: () => void;
  saving: boolean;
  onClose: () => void;
}

export default function TagAssignmentPanel({
  title,
  description,
  definitions,
  activeDefinition,
  selected,
  search,
  onSearchChange,
  onActivate,
  onChange,
  canEdit,
  ready,
  loading,
  error,
  onRetry,
  saving,
  onClose,
}: TagAssignmentPanelProps) {
  const { t } = useTranslation("common");
  const editable = canEdit && ready && !saving;
  const total = Object.values(selected).flat().length;
  const name = (definition: TagDefinition) =>
    getTagDefinitionDisplayName(
      definition.definition_key,
      definition.definition_name,
      t
    );
  const noValue = definitions.filter(
    (definition) => definition.selection_mode === "no_value"
  );
  const dimensions = definitions.filter(
    (definition) => definition.selection_mode !== "no_value"
  );
  const active = dimensions.find(
    ({ definition_id }) => definition_id === activeDefinition?.definition_id
  );
  const activeIds = active ? (selected[active.definition_id] ?? []) : [];
  const single = active?.selection_mode === "single_select";
  const query = search.trim().toLocaleLowerCase();
  const options = active
    ? (active.values ?? [])
        .filter(({ status }) => status === "active")
        .map(({ value_id, display_value }) => ({
          value: value_id,
          label: getTagValueDisplayName(
            active.definition_key,
            display_value,
            t
          ),
        }))
    : [];
  const visibleOptions =
    active &&
    query &&
    !name(active).toLocaleLowerCase().includes(query) &&
    !active.definition_key.toLocaleLowerCase().includes(query)
      ? options.filter(({ label }) => label.toLocaleLowerCase().includes(query))
      : options;
  const setValues = (id: number, values: number[]) =>
    onChange({ ...selected, [id]: values });

  return (
    <section
      role="dialog"
      aria-label={title}
      className="flex max-h-[min(75dvh,540px)] w-[min(440px,calc(100vw-32px))] min-w-0 flex-col overflow-y-auto rounded-lg bg-white [--tag-panel-line:var(--color-border-separator-subtle)]"
      onKeyDown={(event) => {
        if (event.key === "Escape" && !saving) {
          event.stopPropagation();
          onClose();
        }
      }}
    >
      <div className="border-b border-[var(--tag-panel-line)] px-3 py-2.5">
        <h3 className="break-words font-medium">{title}</h3>
        <p className="text-xs text-[var(--color-text-secondary)]">
          {description}
        </p>
      </div>
      <div className="border-b border-[var(--tag-panel-line)] p-2">
        <Input
          autoFocus
          allowClear
          prefix={<Search size={15} aria-hidden />}
          aria-label={t("tagManagement.groupedFilter.search")}
          placeholder={t("tagManagement.groupedFilter.search")}
          value={search}
          onChange={(event) => onSearchChange(event.target.value)}
          onPressEnter={(event) => {
            if (
              event.nativeEvent.isComposing ||
              !editable ||
              !query ||
              !active ||
              visibleOptions.length !== 1
            )
              return;
            const [option] = visibleOptions;
            if (!activeIds.includes(option.value)) {
              setValues(
                active.definition_id,
                single ? [option.value] : [...activeIds, option.value]
              );
            }
          }}
        />
      </div>
      {error ? (
        <Alert
          className="m-2"
          type="error"
          title={t("tagManagement.message.assignmentsLoadFailed")}
          action={
            <Button size="small" onClick={onRetry}>
              {t("repository.common.retry")}
            </Button>
          }
        />
      ) : loading ? (
        <div className="p-8 text-center">
          <Spin size="small" />
        </div>
      ) : (
        <>
          {noValue.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 border-b border-[var(--tag-panel-line)] px-3 py-2">
              <span className="text-xs text-[var(--color-text-secondary)]">
                {t("tagManagement.groupedFilter.noValue")}
              </span>
              {noValue.map((definition) => {
                const value = definition.values?.find(
                  ({ status }) => status === "active"
                );
                return (
                  <Checkbox
                    key={definition.definition_id}
                    className="rounded-md border border-[var(--tag-panel-line)] px-2 py-1"
                    checked={
                      value !== undefined &&
                      (selected[definition.definition_id] ?? []).includes(
                        value.value_id
                      )
                    }
                    disabled={!editable || !value}
                    onChange={(event) => {
                      if (value)
                        setValues(
                          definition.definition_id,
                          event.target.checked ? [value.value_id] : []
                        );
                    }}
                  >
                    {name(definition)}
                  </Checkbox>
                );
              })}
            </div>
          )}
          {dimensions.length > 0 && active ? (
            <div className="grid min-h-52 grid-cols-[minmax(6rem,31%)_minmax(0,1fr)]">
              <div className="flex min-w-0 flex-col gap-1 border-r border-[var(--tag-panel-line)] p-1.5">
                {dimensions.map((definition) => {
                  const count = selected[definition.definition_id]?.length ?? 0;
                  const isActive =
                    definition.definition_id === active.definition_id;
                  return (
                    <button
                      type="button"
                      key={definition.definition_id}
                      aria-pressed={isActive}
                      className={`flex min-w-0 items-center gap-1.5 rounded-md px-2 py-1.5 text-left hover:bg-[var(--color-hover)] ${isActive ? "bg-[var(--color-select)] text-[var(--color-brand)]" : ""}`}
                      onClick={() => onActivate(definition.definition_id)}
                    >
                      <span
                        className="min-w-0 flex-1 truncate"
                        title={name(definition)}
                      >
                        {name(definition)}
                      </span>
                      {count > 0 && (
                        <span className="rounded-full bg-[var(--color-brand)] px-1.5 text-xs text-white">
                          {count}
                        </span>
                      )}
                      <ChevronRight
                        size={14}
                        className="shrink-0"
                        aria-hidden
                      />
                    </button>
                  );
                })}
              </div>
              <div className="min-w-0 p-2">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 px-1 pb-1.5">
                  <span className="break-all font-medium">{name(active)}</span>
                  <span className="text-xs text-[var(--color-text-secondary)]">
                    {t(
                      single
                        ? "tagManagement.form.singleSelect"
                        : "tagManagement.form.multiSelect"
                    )}
                  </span>
                </div>
                {single ? (
                  <Radio.Group
                    className="!flex flex-col gap-1"
                    value={activeIds[0]}
                    disabled={!editable}
                    onChange={(event) =>
                      setValues(active.definition_id, [event.target.value])
                    }
                  >
                    {visibleOptions.map(({ value, label }) => (
                      <Radio
                        className={`!m-0 rounded-md px-2 py-1.5 ${activeIds.includes(value) ? "bg-[var(--color-select)]" : ""}`}
                        key={value}
                        value={value}
                      >
                        {label}
                      </Radio>
                    ))}
                  </Radio.Group>
                ) : (
                  <Checkbox.Group
                    className="!flex flex-col gap-1"
                    value={activeIds}
                    disabled={!editable}
                    onChange={(values) => {
                      const visibleIds = new Set(
                        visibleOptions.map(({ value }) => value)
                      );
                      setValues(active.definition_id, [
                        ...new Set([
                          ...activeIds.filter((id) => !visibleIds.has(id)),
                          ...values,
                        ]),
                      ]);
                    }}
                  >
                    {visibleOptions.map(({ value, label }) => (
                      <Checkbox
                        className={`!m-0 rounded-md px-2 py-1.5 ${activeIds.includes(value) ? "bg-[var(--color-select)]" : ""}`}
                        key={value}
                        value={value}
                      >
                        {label}
                      </Checkbox>
                    ))}
                  </Checkbox.Group>
                )}
              </div>
            </div>
          ) : noValue.length === 0 ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={t(
                query
                  ? "tagManagement.empty.noMatchingDefinitions"
                  : "tagManagement.empty.noActiveDefinitions"
              )}
            />
          ) : null}
        </>
      )}
      <div className="flex flex-wrap items-center gap-2 border-t border-[var(--tag-panel-line)] px-3 py-2">
        <span className="mr-auto text-xs text-[var(--color-text-secondary)]">
          {t("tagManagement.assignmentPanel.selected", { count: total })}
        </span>
        {canEdit && (
          <Button
            type="link"
            size="small"
            disabled={!editable || !total}
            onClick={() => onChange({})}
          >
            {t("tagManagement.assignmentPanel.clear")}
          </Button>
        )}
      </div>
    </section>
  );
}
