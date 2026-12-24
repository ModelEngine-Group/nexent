// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button, Input, Select, Tooltip } from "antd";
import { ChevronLeft, ChevronRight, Search } from "lucide-react";

import GraphNodeIcon from "./GraphNodeIcon";
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";
import { isChunk, nodeSource, type NodeLink } from "./utils/graphNodeDetail";
import styles from "./GraphInspector.module.css";

type Node = NodeLink["node"];
export function SectionHeading({
  title,
  total,
  page,
  size,
  onPage,
}: {
  title: string;
  total: number;
  page: number;
  size: number;
  onPage: (page: number) => void;
}) {
  const { t } = useTranslation();
  const last = Math.ceil(total / size);
  return (
    <div className="flex h-7 items-center gap-1.5 text-xs">
      <h4 className="font-semibold text-gray-900">{title}</h4>
      <span
        className="rounded bg-slate-100 px-1.5 py-0.5 tabular-nums text-slate-600"
        title={t("aidpKnowledge.graphInView")}
      >
        {total}
      </span>
      {last > 1 && (
        <div className="ml-auto flex items-center gap-2 text-slate-500">
          <Button
            size="small"
            aria-label={t("aidpKnowledge.graphPrev", { title })}
            icon={<ChevronLeft size={14} />}
            disabled={page <= 1}
            onClick={() => onPage(page - 1)}
          />
          <span className="min-w-12 text-center tabular-nums">
            {page} / {last}
          </span>
          <Button
            size="small"
            aria-label={t("aidpKnowledge.graphNext", { title })}
            icon={<ChevronRight size={14} />}
            disabled={page >= last}
            onClick={() => onPage(page + 1)}
          />
        </div>
      )}
    </div>
  );
}

function nameOf(node: Node) {
  return (isChunk(node) && nodeSource(node).name) || node.name;
}

function Endpoint({
  node,
  current,
  onNavigate,
}: {
  node: Node;
  current: boolean;
  onNavigate: (id: string) => void;
}) {
  const { t } = useTranslation();
  const name = nameOf(node);
  const label =
    current && isChunk(node)
      ? t("aidpKnowledge.graphThisChunk")
      : current && node.type === "event"
        ? t("aidpKnowledge.graphThisEvent")
        : name;
  const content = (
    <>
      <span className={styles.icon} data-type={node.type}>
        <GraphNodeIcon type={node.type} size={13} />
      </span>
      <span className="truncate">{label}</span>
    </>
  );
  return (
    <Tooltip title={name}>
      {current ? (
        <span className={styles.current} data-type={node.type}>
          {content}
        </span>
      ) : (
        <button
          type="button"
          className={styles.peer}
          onClick={() => onNavigate(node.id)}
        >
          {content}
        </button>
      )}
    </Tooltip>
  );
}

export default function GraphNodeLinks({
  node,
  links,
  onRelation,
  onNavigate,
  compact,
}: {
  node: Node;
  links: NodeLink[];
  onRelation: (id: string) => void;
  onNavigate: (id: string) => void;
  compact: boolean;
}) {
  const { t } = useTranslation();
  const names = useGraphRelationNames();
  const [query, setQuery] = useState("");
  const [direction, setDirection] = useState("all");
  const [relation, setRelation] = useState<string>();
  const [page, setPage] = useState(1);
  const size = compact ? 4 : 5;
  const rows = useMemo(
    () =>
      links.filter((link) => {
        if (isChunk(node)) return link.relation !== "CHUNK_HOP";
        return (
          link.incoming ||
          !isChunk(link.node) ||
          link.relation !==
            (node.type === "event" ? "event_2_chunk" : "text_conclude")
        );
      }),
    [links, node]
  );
  const options = useMemo(
    () =>
      Array.from(new Set(rows.map((item) => item.relation)), (value) => ({
        value,
        label: names.label(value),
      })),
    [names, rows]
  );
  const keyword = query.trim().toLowerCase();
  const filtered = useMemo(
    () =>
      rows.filter(
        (item) =>
          (!relation || item.relation === relation) &&
          (direction === "all" || item.incoming === (direction === "in")) &&
          (!keyword ||
            [nameOf(item.node), names.full(item.relation)].some((s) =>
              s.toLowerCase().includes(keyword)
            ))
      ),
    [rows, relation, direction, keyword, names]
  );
  const active = Math.max(1, Math.min(page, Math.ceil(filtered.length / size)));
  if (!rows.length) return null;
  return (
    <section className={styles.section}>
      <SectionHeading
        title={t("aidpKnowledge.graphConnections")}
        total={filtered.length}
        page={active}
        size={size}
        onPage={setPage}
      />
      {(rows.length > size || query || direction !== "all" || relation) && (
        <div className="my-1.5 grid grid-cols-[1.45fr_1fr_1fr] gap-1.5">
          <Input
            size="small"
            prefix={<Search size={13} className="text-slate-400" />}
            allowClear
            placeholder={t("aidpKnowledge.graphSearchLinks")}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setPage(1);
            }}
          />
          <Select
            size="small"
            allowClear
            popupMatchSelectWidth={false}
            className="min-w-0"
            placeholder={t("aidpKnowledge.graphEveryRelation")}
            options={options}
            value={relation}
            onChange={(value) => {
              setRelation(value);
              setPage(1);
            }}
          />
          <Select
            size="small"
            className="min-w-0"
            options={["all", "in", "out"].map((value, i) => ({
              value,
              label: [
                t("aidpKnowledge.graphEveryDirection"),
                t("aidpKnowledge.graphIn"),
                t("aidpKnowledge.graphOut"),
              ][i],
            }))}
            value={direction}
            onChange={(value) => {
              setDirection(value);
              setPage(1);
            }}
          />
        </div>
      )}
      {!filtered.length && (
        <div className="py-3 text-center text-xs text-gray-500">
          {t("aidpKnowledge.graphNoMatchingLinks")}
        </div>
      )}
      {filtered.slice((active - 1) * size, active * size).map((link) => (
        <div key={link.edgeId} className={styles.row}>
          <Endpoint
            node={link.incoming ? link.node : node}
            current={!link.incoming}
            onNavigate={onNavigate}
          />
          <Tooltip title={names.full(link.relation)}>
            <button
              type="button"
              className={styles.relation}
              onClick={() => onRelation(link.edgeId)}
            >
              <span className="truncate bg-white px-1">
                {names.label(link.relation)}
              </span>
            </button>
          </Tooltip>
          <Endpoint
            node={link.incoming ? node : link.node}
            current={link.incoming}
            onNavigate={onNavigate}
          />
        </div>
      ))}
    </section>
  );
}
