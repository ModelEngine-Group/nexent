// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useRef, useState } from "react";
import { Button, Input, Radio, Select, Switch, Tooltip } from "antd";
import { PlusOutlined } from "@ant-design/icons";
import { CircleHelp, Search, X } from "lucide-react";
import { useTranslation } from "react-i18next";

import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import type { AidpOntologyMetadataField } from "@/ext_components/aidp/shared/types/ontology";
import type { AidpDocumentItem } from "@/ext_components/aidp/shared/types/management";
import type {
  AidpFilterCondition,
  AidpMetadataFilter,
  AidpMetadataFilterMatch,
  AidpMetadataFilterOperator,
} from "@/types/knowledgeScope";

const FIELD_OPERATORS: Record<
  NonNullable<AidpFilterCondition["field_type"]>,
  AidpMetadataFilterOperator[]
> = {
  string: [
    "contains",
    "not_contains",
    "is",
    "is_not",
    "starts_with",
    "ends_with",
    "in",
    "not_in",
  ],
  number: ["=", "!=", ">", ">=", "<", "<="],
  date: ["before", "after"],
};

const OPERATOR_LABELS: Partial<Record<AidpMetadataFilterOperator, string>> = {
  contains: "filterOperatorContains",
  not_contains: "filterOperatorNotContains",
  is: "filterOperatorIs",
  is_not: "filterOperatorIsNot",
  starts_with: "filterOperatorStartsWith",
  ends_with: "filterOperatorEndsWith",
  in: "filterOperatorIn",
  not_in: "filterOperatorNotIn",
  before: "filterOperatorBefore",
  after: "filterOperatorAfter",
  empty: "filterOperatorEmpty",
  not_empty: "filterOperatorNotEmpty",
};

function inputMode(operator: AidpMetadataFilterOperator) {
  if (operator === "empty" || operator === "not_empty") return "none";
  if (operator === "in" || operator === "not_in") return "list";
  return "single";
}

export function isValidFilterCondition(condition: AidpFilterCondition) {
  const { operator, value, field_type: type } = condition;
  if ("conditions" in condition || "condition_groups" in condition)
    return false;
  if (inputMode(operator) === "none") return value == null;
  if (!FIELD_OPERATORS[type ?? "string"]?.includes(operator)) return false;
  if (inputMode(operator) === "list") {
    return (
      Array.isArray(value) &&
      value.length > 0 &&
      value.every((item) => item.trim().length > 0 && item.trim().length <= 256)
    );
  }
  if (typeof value !== "string" || !value.trim() || value.trim().length > 256)
    return false;
  if (type === "number")
    return (
      /^-?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(value) &&
      Number.isFinite(Number(value))
    );
  if (type === "date") {
    const date = new Date(value);
    return (
      /^\d{4}-\d{2}-\d{2}$/.test(value) &&
      !Number.isNaN(date.getTime()) &&
      date.toISOString().slice(0, 10) === value
    );
  }
  return true;
}

/** One KB the file-name search may query. */
export interface FileSearchTarget {
  id: string;
  name: string;
}

interface FileSearchResult {
  name: string;
  knowledgeBases: string[];
}

interface AdvancedMetadataFilterProps {
  value: AidpMetadataFilter;
  targets: FileSearchTarget[];
  missingField: boolean;
  metadata: {
    fields: AidpOntologyMetadataField[];
    loading: boolean;
    failed: boolean;
  };
  disabled?: boolean;
  onChange: (value: AidpMetadataFilter) => void;
}

const MAX_CONDITIONS = 20;
const SEARCH_PAGE_SIZE = 20;
const SEARCH_CONCURRENCY = 3;
const SEARCH_TIMEOUT_MS = 8000;
const SEARCH_DISPLAY_LIMIT = 50;

function searchableFileName(item: AidpDocumentItem): string {
  return (item.original_file_name || item.file_name).trim();
}

function FilterConditionRow({
  condition,
  fields,
  targets,
  disabled,
  canRemove,
  onChange,
  onRemove,
}: {
  condition: AidpFilterCondition;
  fields: AidpOntologyMetadataField[];
  targets: FileSearchTarget[];
  disabled: boolean;
  canRemove: boolean;
  onChange: (condition: AidpFilterCondition) => void;
  onRemove: () => void;
}) {
  const { t } = useTranslation();
  const [results, setResults] = useState<FileSearchResult[] | null>(null);
  const [searching, setSearching] = useState(false);
  const generationRef = useRef(0);
  const controllersRef = useRef<Set<AbortController>>(new Set());

  const abortSearches = () => {
    generationRef.current += 1;
    controllersRef.current.forEach((controller) => controller.abort());
    controllersRef.current.clear();
    setSearching(false);
  };

  useEffect(() => () => abortSearches(), []);

  const updateCondition = (next: AidpFilterCondition) => {
    setResults(null);
    onChange(next);
  };

  const runSearch = () => {
    const keyword = singleValue.trim();
    if (!keyword || disabled) return;
    abortSearches();
    const generation = generationRef.current;
    setResults([]);
    if (targets.length === 0) {
      setSearching(false);
      return;
    }
    setSearching(true);

    const aggregated = new Map<string, FileSearchResult>();
    const queue = [...targets];
    const worker = async () => {
      while (queue.length > 0) {
        if (generation !== generationRef.current) return;
        const target = queue.shift();
        if (!target) return;
        const controller = new AbortController();
        controllersRef.current.add(controller);
        const timeout = window.setTimeout(
          () => controller.abort(),
          SEARCH_TIMEOUT_MS
        );
        try {
          const items = await aidpKnowledgeService.listIngestedFiles(
            target.id,
            1,
            SEARCH_PAGE_SIZE,
            keyword,
            controller.signal
          );
          if (
            controller.signal.aborted ||
            generation !== generationRef.current
          ) {
            return;
          }
          items.forEach((item) => {
            const name = searchableFileName(item);
            if (!name) return;
            const existing = aggregated.get(name);
            if (existing) {
              if (!existing.knowledgeBases.includes(target.name)) {
                existing.knowledgeBases.push(target.name);
              }
              return;
            }
            aggregated.set(name, { name, knowledgeBases: [target.name] });
          });
          setResults(
            Array.from(aggregated.values()).sort((left, right) =>
              left.name.localeCompare(right.name)
            )
          );
        } catch {
          // A failed KB stays silent; other KBs still contribute results.
        } finally {
          window.clearTimeout(timeout);
          controllersRef.current.delete(controller);
        }
      }
    };

    const workers = Array.from(
      { length: Math.min(SEARCH_CONCURRENCY, targets.length) },
      () => worker()
    );
    void Promise.all(workers).then(() => {
      if (generation !== generationRef.current) return;
      setSearching(false);
      setResults(
        Array.from(aggregated.values()).sort((left, right) =>
          left.name.localeCompare(right.name)
        )
      );
    });
  };

  const pickResult = (name: string) => {
    setResults(null);
    onChange({ operator: condition.operator, value: name });
  };

  const isFilename = !condition.field_name;
  const isText = isFilename || condition.field_type === "string";
  const singleValue =
    typeof condition.value === "string" ? condition.value : "";
  const mode = inputMode(condition.operator);
  const operators: AidpMetadataFilterOperator[] = [
    ...FIELD_OPERATORS[condition.field_type ?? "string"],
    "empty",
    "not_empty",
  ];
  const visibleResults = results ? results.slice(0, SEARCH_DISPLAY_LIMIT) : [];

  return (
    <div className="flex items-start gap-2">
      <Select
        className="w-[28%] shrink-0"
        aria-label={t("chat.knowledgeScope.filterField")}
        value={condition.field_name ?? ""}
        options={[
          { value: "", label: t("chat.knowledgeScope.filterFilename") },
          ...fields.map((field) => ({
            value: field.field_name,
            label: field.field_name,
          })),
        ]}
        disabled={disabled}
        onChange={(name) => {
          abortSearches();
          const field = fields.find((item) => item.field_name === name);
          updateCondition(
            field
              ? {
                  field_name: field.field_name,
                  field_type: field.field_type,
                  operator: FIELD_OPERATORS[field.field_type][0],
                  value: "",
                }
              : { operator: "contains", value: "" }
          );
        }}
      />
      <Select
        className="w-28 shrink-0"
        value={condition.operator}
        disabled={disabled}
        options={operators.map((operator) => ({
          value: operator,
          label: OPERATOR_LABELS[operator]
            ? t(`chat.knowledgeScope.${OPERATOR_LABELS[operator]}`)
            : operator,
        }))}
        onChange={(operator) => {
          abortSearches();
          const nextMode = inputMode(operator);
          updateCondition({
            ...condition,
            operator,
            value:
              nextMode === mode
                ? condition.value
                : nextMode === "none"
                  ? undefined
                  : nextMode === "list"
                    ? []
                    : "",
          });
        }}
      />
      <div className="min-w-0 flex-1">
        {mode === "none" ? null : mode === "list" ? (
          <Select
            mode="tags"
            className="w-full"
            open={false}
            disabled={disabled}
            placeholder={t("chat.knowledgeScope.filterListPlaceholder")}
            value={Array.isArray(condition.value) ? condition.value : []}
            onChange={(values: string[]) =>
              updateCondition({
                ...condition,
                value: Array.from(
                  new Set(values.map((v) => v.trim()).filter(Boolean))
                ),
              })
            }
          />
        ) : !isFilename ? (
          <Input
            type={isText ? "text" : condition.field_type}
            step={condition.field_type === "number" ? "any" : undefined}
            aria-label={condition.field_name}
            value={singleValue}
            disabled={disabled}
            maxLength={256}
            placeholder={t(
              condition.field_type === "number"
                ? "chat.knowledgeScope.filterNumber"
                : "chat.knowledgeScope.filterValue"
            )}
            onChange={(event) =>
              updateCondition({ ...condition, value: event.target.value })
            }
          />
        ) : (
          <Input
            value={singleValue}
            disabled={disabled}
            allowClear
            maxLength={256}
            placeholder={t("chat.knowledgeScope.filterFileNamePlaceholder")}
            onChange={(event) =>
              updateCondition({
                operator: condition.operator,
                value: event.target.value,
              })
            }
            onPressEnter={(event) => {
              event.preventDefault();
              runSearch();
            }}
            suffix={
              <Search
                className="size-3.5 cursor-pointer text-muted-foreground"
                aria-label={t("chat.knowledgeScope.filterSearchAction")}
                onClick={runSearch}
              />
            }
          />
        )}
        {searching ? (
          <div className="mt-2 text-xs text-muted-foreground">
            {t("chat.knowledgeScope.filterSearching")}
          </div>
        ) : results !== null ? (
          <div className="mt-2 max-h-60 overflow-y-auto rounded-md border border-border">
            {targets.length === 0 ? (
              <div className="px-3 py-2 text-xs text-muted-foreground">
                {t("chat.knowledgeScope.filterSearchNoTargets")}
              </div>
            ) : visibleResults.length === 0 ? (
              <div className="px-3 py-2 text-xs text-muted-foreground">
                {t("chat.knowledgeScope.filterSearchEmpty")}
              </div>
            ) : (
              <>
                {visibleResults.map((result) => (
                  <button
                    key={result.name}
                    type="button"
                    disabled={disabled}
                    className="flex w-full items-center justify-between gap-3 border-b border-border px-3 py-2 text-left last:border-0 hover:bg-accent disabled:cursor-not-allowed"
                    onClick={() => pickResult(result.name)}
                  >
                    <span className="min-w-0 truncate text-[13px]">
                      {result.name}
                    </span>
                    <span className="max-w-[45%] shrink-0 truncate text-[11px] text-muted-foreground">
                      {result.knowledgeBases.length > 1
                        ? t("chat.knowledgeScope.filterSearchSameName", {
                            count: result.knowledgeBases.length,
                          })
                        : result.knowledgeBases[0]}
                    </span>
                  </button>
                ))}
                {results.length > SEARCH_DISPLAY_LIMIT ? (
                  <div className="px-3 py-2 text-[11px] text-muted-foreground">
                    {t("chat.knowledgeScope.filterSearchTruncated", {
                      count: SEARCH_DISPLAY_LIMIT,
                    })}
                  </div>
                ) : null}
              </>
            )}
          </div>
        ) : null}
      </div>
      {canRemove ? (
        <Button
          type="text"
          size="small"
          className="mt-0.5 shrink-0 text-muted-foreground"
          icon={<X size={14} />}
          aria-label={t("chat.knowledgeScope.filterRemoveCondition")}
          disabled={disabled}
          onClick={onRemove}
        />
      ) : null}
    </div>
  );
}

export function AdvancedMetadataFilter({
  value,
  targets,
  metadata,
  missingField,
  disabled = false,
  onChange,
}: AdvancedMetadataFilterProps) {
  const { t } = useTranslation();
  const enabled = Boolean(value.enabled);
  const match: AidpMetadataFilterMatch = value.match === "any" ? "any" : "all";
  const conditions =
    value.conditions.length > 0
      ? value.conditions
      : [{ operator: "contains" as AidpMetadataFilterOperator, value: "" }];
  const [conditionKeys, setConditionKeys] = useState(() =>
    Array.from({ length: MAX_CONDITIONS }, (_, index) => index)
  );
  const targetKey = JSON.stringify(targets.map((target) => target.id));

  const commit = (
    nextMatch: AidpMetadataFilterMatch,
    nextConditions: AidpFilterCondition[]
  ) => {
    onChange({ enabled: true, match: nextMatch, conditions: nextConditions });
  };

  const updateCondition = (index: number, condition: AidpFilterCondition) => {
    commit(
      match,
      conditions.map((item, itemIndex) =>
        itemIndex === index ? condition : item
      )
    );
  };

  const removeCondition = (index: number) => {
    setConditionKeys((keys) => [
      ...keys.slice(0, index),
      ...keys.slice(index + 1),
      keys[index],
    ]);
    commit(
      match,
      conditions.filter((_, itemIndex) => itemIndex !== index)
    );
  };

  const addCondition = () => {
    if (conditions.length >= MAX_CONDITIONS) return;
    commit(match, [...conditions, { operator: "contains", value: "" }]);
  };

  return (
    <div className="border-t border-border px-1 pb-1 pt-3">
      <div className="flex items-center gap-2">
        <span
          className={
            disabled ? "text-sm text-muted-foreground" : "text-sm font-medium"
          }
        >
          {t("chat.knowledgeScope.advancedFilter")}
        </span>
        <Tooltip title={t("chat.knowledgeScope.advancedFilterHint")}>
          <CircleHelp
            tabIndex={0}
            className="size-3.5 text-muted-foreground"
            aria-label={t("chat.knowledgeScope.advancedFilterHint")}
          />
        </Tooltip>
        <Switch
          size="small"
          aria-label={t("chat.knowledgeScope.advancedFilter")}
          checked={enabled}
          disabled={disabled}
          onChange={(checked) =>
            onChange({
              enabled: checked,
              match,
              conditions: checked ? conditions : value.conditions,
            })
          }
        />
        {!enabled ? (
          <span className="ml-auto text-xs text-muted-foreground">
            {t("chat.knowledgeScope.advancedFilterOffHint")}
          </span>
        ) : null}
      </div>
      {enabled ? (
        <div className="mt-2 max-h-[32vh] space-y-2 overflow-y-auto pr-1">
          <p className="text-xs text-muted-foreground">
            {t("chat.knowledgeScope.advancedFilterOnHint")}
          </p>
          {metadata.loading ? (
            <p className="text-xs text-muted-foreground">
              {t("chat.knowledgeScope.filterLoading")}
            </p>
          ) : metadata.failed || missingField || !targets.length ? (
            <p role="alert" className="text-xs text-amber-700">
              {t(
                !targets.length
                  ? "chat.knowledgeScope.filterSearchNoTargets"
                  : metadata.failed
                    ? "chat.knowledgeScope.filterLoadFailed"
                    : "chat.knowledgeScope.filterStale"
              )}
            </p>
          ) : null}
          <div className="space-y-2">
            {conditions.map((condition, index) => (
              <FilterConditionRow
                key={targetKey + conditionKeys[index]}
                condition={condition}
                fields={metadata.fields}
                targets={targets}
                disabled={disabled}
                canRemove={conditions.length > 1}
                onChange={(next) => updateCondition(index, next)}
                onRemove={() => removeCondition(index)}
              />
            ))}
          </div>
          <Button
            type="link"
            style={{
              alignSelf: "flex-start",
              height: 24,
              padding: 0,
              fontSize: 13,
            }}
            icon={<PlusOutlined />}
            disabled={disabled || conditions.length >= MAX_CONDITIONS}
            onClick={addCondition}
          >
            {t("chat.knowledgeScope.filterAddCondition")} ({conditions.length}/
            {MAX_CONDITIONS})
          </Button>
          <div className="flex items-center gap-3 pt-1">
            <span className="text-[13px]">
              {t("chat.knowledgeScope.filterMatchLabel")}
            </span>
            <Radio.Group
              value={match}
              disabled={disabled}
              onChange={(event) =>
                commit(
                  event.target.value as AidpMetadataFilterMatch,
                  conditions
                )
              }
              className="flex flex-wrap gap-4 text-sm leading-[22px] text-[#191919]"
            >
              <Radio value="all">
                {t("chat.knowledgeScope.filterMatchAll")}
              </Radio>
              <Radio value="any">
                {t("chat.knowledgeScope.filterMatchAny")}
              </Radio>
            </Radio.Group>
          </div>
        </div>
      ) : null}
    </div>
  );
}
