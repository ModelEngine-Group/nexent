// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  DatePicker,
  Empty,
  Flex,
  Input,
  Pagination,
  Select,
  Spin,
  Tag,
  Typography,
} from "antd";
import { ChevronDown, ChevronUp, Search } from "lucide-react";
import dayjs, { type Dayjs } from "dayjs";
import {
  useEvolutionAccess,
  useEvolutionText,
} from "@/hooks/evolution/useEvolution";
import { evolutionService } from "@/services/evolutionService";
import type { DiagnosisFilters } from "@/types/evolution";
import { readable } from "@/lib/diagnosis";

export function DiagnosisHistory({
  active,
  auto,
  open,
}: {
  active?: number;
  auto: boolean;
  open: (id: number) => void;
}) {
  const { scope } = useEvolutionAccess();
  const t = useEvolutionText();
  const label = (key: string) => t("diagnosis." + key);
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState({ keyword: "", agent: "" });
  const [filters, setFilters] = useState<DiagnosisFilters>({});
  const [expanded, setExpanded] = useState(false);
  const activeCount = [
    filters.since,
    search.agent.trim(),
    filters.source,
    filters.result,
  ].filter(Boolean).length;
  function change(patch: DiagnosisFilters) {
    setPage(1);
    setFilters((old) => ({ ...old, ...patch }));
  }
  useEffect(() => {
    const delay = setTimeout(() => {
      if (
        search.keyword.trim() !== (filters.keyword ?? "") ||
        search.agent.trim() !== (filters.agent ?? "")
      )
        change({ keyword: search.keyword.trim(), agent: search.agent.trim() });
    }, 300);
    return () => clearTimeout(delay);
  }, [search, filters.keyword, filters.agent]);
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["diagnosisHistory", ...scope, page, filters],
    queryFn: ({ signal }) =>
      evolutionService.diagnosisHistory(page, signal, filters),
    refetchInterval: (query) =>
      query.state.data?.items.some((row) => row.job_status) ? 3000 : false,
    retry: false,
    gcTime: 0,
  });
  const first = data?.items.find((row) => !row.unavailable)?.history_id;
  useEffect(() => {
    if (auto && first) open(first);
  }, [first, auto, open]);
  const range = (start: Dayjs, end: Dayjs): [Dayjs, Dayjs] => [
    start.startOf("day"),
    end.endOf("day"),
  ];
  const presets = [
    ["today", 0],
    ["yesterday", 1],
    ["week", 6],
    ["month", 29],
  ] as const;
  const options = (keys: string[]) =>
    keys.map((key) => ({ value: key, label: label(key) }));
  return (
    <aside className="flex min-h-0 min-w-0 flex-col gap-3 border-[var(--color-border)] md:border-e md:pe-4">
      <Flex align="center" justify="space-between" wrap>
        <strong>
          {label("history")}
          {data && " (" + data.total + ")"}
        </strong>
        <Button
          type="link"
          size="small"
          aria-expanded={expanded}
          onClick={() => setExpanded((value) => !value)}
        >
          {label("advancedFilters")}
          {activeCount > 0 && " (" + activeCount + ")"}
          {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
        </Button>
      </Flex>
      <Input
        allowClear
        prefix={
          <Search
            size={14}
            aria-hidden
            className="text-[var(--color-text-secondary)]"
          />
        }
        aria-label={label("search")}
        placeholder={label("search")}
        maxLength={200}
        value={search.keyword}
        onChange={(ev) => setSearch({ ...search, keyword: ev.target.value })}
      />
      {expanded && (
        <div className="flex flex-col gap-2">
          <DatePicker.RangePicker
            className="w-full"
            value={
              filters.since && filters.until
                ? [
                    dayjs(filters.since),
                    dayjs(filters.until).subtract(1, "day"),
                  ]
                : null
            }
            presets={presets.map(([key, n]) => ({
              label: label(key),
              value: () =>
                range(
                  dayjs().subtract(n, "day"),
                  key === "yesterday" ? dayjs().subtract(1, "day") : dayjs()
                ),
            }))}
            onChange={(r) =>
              change({
                since: r?.[0]?.startOf("day").toISOString(),
                until: r?.[1]?.startOf("day").add(1, "day").toISOString(),
              })
            }
          />
          <Input
            allowClear
            aria-label={label("agentFilter")}
            placeholder={label("agentFilter")}
            value={search.agent}
            maxLength={100}
            onChange={(ev) => setSearch({ ...search, agent: ev.target.value })}
          />
          <div className="grid grid-cols-2 gap-2">
            <Select
              allowClear
              aria-label={label("source")}
              placeholder={label("source")}
              options={options(["reply", "execution", "evaluation"])}
              value={filters.source}
              onChange={(source) => change({ source })}
            />
            <Select
              allowClear
              aria-label={label("result")}
              placeholder={label("result")}
              options={options([
                "running",
                "findings",
                "no_findings",
                "insufficient_evidence",
                "failed",
              ])}
              value={filters.result}
              onChange={(result) => change({ result })}
            />
          </div>
          <Button
            type="text"
            className="self-end"
            size="small"
            onClick={() => {
              setSearch({ keyword: "", agent: "" });
              setFilters({});
              setPage(1);
            }}
          >
            {label("reset")}
          </Button>
        </div>
      )}
      <div
        key={JSON.stringify([filters, page])}
        className="min-h-0 flex-1 overflow-y-auto max-md:max-h-60"
      >
        {isLoading && <Spin />}
        {isError && (
          <Alert
            type="warning"
            title={label("unavailable")}
            action={<Button onClick={() => refetch()}>{t("load")}</Button>}
          />
        )}
        {data && !data.items.length && (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={label(
              Object.values(filters).some(Boolean) ? "noMatch" : "noHistory"
            )}
          />
        )}
        {data?.items.map((row) => {
          const m = dayjs(row.create_time);
          const status =
            row.job_status ||
            ["findings", "failed", "insufficient_evidence"].find(
              (k) => row.summary[k]
            ) ||
            "no_findings";
          return (
            <div key={row.history_id}>
              <button
                type="button"
                disabled={row.unavailable}
                aria-current={active === row.history_id}
                onClick={() => open(row.history_id)}
                className="mb-1 w-full rounded-lg border border-transparent p-3 text-start hover:bg-[var(--color-hover)] aria-[current=true]:border-[var(--color-brand)] aria-[current=true]:bg-[var(--color-info-subtler)] disabled:cursor-not-allowed"
              >
                <Flex justify="space-between" align="center">
                  <span>{m.format("YYYY-MM-DD HH:mm:ss")}</span>
                  <Tag
                    color={
                      row.job_status
                        ? "processing"
                        : status === "findings"
                          ? "orange"
                          : status === "failed"
                            ? "red"
                            : "default"
                    }
                  >
                    {label(status)}
                  </Tag>
                </Flex>
                <strong className="my-1 line-clamp-2 break-words">
                  {row.unavailable
                    ? label("source_unavailable")
                    : readable(row.title) ||
                      label(row.job_status ? "title" : "viewReport")}
                </strong>
                <Typography.Text type="secondary" className="text-xs">
                  {[
                    ...(row.agents ?? []),
                    ...["replies", "executions", "cases"]
                      .filter((k) => row.summary[k])
                      .map((k) => label(k) + " " + row.summary[k]),
                  ].join(" · ")}
                </Typography.Text>
              </button>
            </div>
          );
        })}
      </div>
      <Pagination
        className="shrink-0"
        size="small"
        hideOnSinglePage
        current={page}
        pageSize={10}
        showSizeChanger={false}
        total={data?.total}
        onChange={setPage}
      />
    </aside>
  );
}
