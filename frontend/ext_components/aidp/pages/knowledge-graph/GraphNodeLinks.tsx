// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button, Input, Tooltip } from "antd";
import {
  ArrowDownLeft,
  ArrowUpRight,
  GitBranch,
  ChevronRight,
  Search,
} from "lucide-react";

import { useGraphRelationNames } from "./hooks/useGraphRelationNames";
import {
  aliasRole,
  isChunk,
  nodeSource,
  type NodeLink,
} from "./utils/graphNodeDetail";

interface NodeLinksProps {
  node: NodeLink["node"];
  onRelation: (edgeId: string) => void;
  links: NodeLink[];
  onNavigate: (id: string) => void;
}

const PREVIEW = 5;

function linkName(node: NodeLink["node"]) {
  const file = isChunk(node) ? nodeSource(node).name : "";
  return file || (node.name === node.id ? "" : node.name);
}

export default function GraphNodeLinks({
  node: current,
  onRelation,
  links,
  onNavigate,
}: NodeLinksProps) {
  const { t } = useTranslation();
  const relations = useGraphRelationNames();
  const nodeId = current.id;
  const [filter, setFilter] = useState("");
  const [limit, setLimit] = useState(PREVIEW);
  const [pageSizes, setPageSizes] = useState<Record<string, number>>({});
  const sections = useMemo(() => {
    // These are display labels, independent of the triple API's structural
    // relation filters. Keep the provider's code and direction intact.
    const label = ({ incoming, relation, node }: NodeLink) => {
      if (node.id === nodeId) return relations.label(relation);
      switch (relation) {
        case "is_a":
          return t(
            incoming
              ? "aidpKnowledge.graphSubtypes"
              : "aidpKnowledge.graphSupertypes"
          );
        case "alias_of": {
          const role = aliasRole(node, current);
          return role ? t(role) : relations.label(relation);
        }
        case "node_2_event":
          return incoming
            ? t("aidpKnowledge.graphParticipants")
            : relations.label(relation);
        case "event_2_chunk":
        case "text_conclude":
          if (!incoming) return t("aidpKnowledge.graphSourceChunks");
          if (node.type === "event")
            return t("aidpKnowledge.graphMentionedEvents");
          if (node.type === "entity")
            return t("aidpKnowledge.graphMentionedEntities");
      }
      return relations.label(relation);
    };
    const query = filter.trim().toLowerCase();
    const groups = new Map<
      string,
      { title: string; items: Map<string, NodeLink> }
    >();
    for (const link of links) {
      const { node, relation, incoming } = link;
      const title = label(link);
      if (
        query &&
        ![linkName(node), node.name, title, relation].some((value) =>
          value.toLowerCase().includes(query)
        )
      )
        continue;
      const key = JSON.stringify([relation, incoming, title]);
      if (!groups.has(key)) groups.set(key, { title, items: new Map() });
      groups.get(key)?.items.set(link.edgeId, link);
    }
    return Array.from(groups, ([key, group]) => ({
      key,
      title: group.title,
      items: Array.from(group.items.values()),
    }));
  }, [filter, links, nodeId, relations, t, current]);

  return (
    <section className="space-y-2 border-t border-gray-100 pt-3">
      <h4 className="text-sm font-semibold">
        {t("aidpKnowledge.graphVisibleConnections")}
      </h4>
      {(filter || links.length > PREVIEW) && (
        <Input
          allowClear
          size="small"
          prefix={<Search size={14} aria-hidden />}
          aria-label={t("aidpKnowledge.graphFilterLinks")}
          placeholder={t("aidpKnowledge.graphFilterLinks")}
          value={filter}
          onChange={(event) => {
            setFilter(event.target.value);
            setLimit(PREVIEW);
            setPageSizes({});
          }}
        />
      )}
      {!sections.length && (
        <p className="text-xs text-gray-500">
          {t(
            filter
              ? "aidpKnowledge.graphNoMatchingLinks"
              : "aidpKnowledge.graphNoVisibleLinks"
          )}
        </p>
      )}
      <div>
        {sections.slice(0, limit).map(({ key, title, items }) => {
          const { incoming, relation } = items[0];
          const Direction = incoming ? ArrowDownLeft : ArrowUpRight;
          const direction = t(
            incoming
              ? "aidpKnowledge.graphIncoming"
              : "aidpKnowledge.graphOutgoing"
          );
          const size = pageSizes[key] ?? PREVIEW;
          const compact = items.length === 1;
          const relationLabel = (
            <Tooltip title={direction + " · " + relation}>
              <span className="flex min-w-0 items-center gap-1">
                <Direction
                  size={14}
                  className="shrink-0"
                  aria-label={direction}
                />
                <span className="truncate">{title}</span>
              </span>
            </Tooltip>
          );
          return (
            <div key={key}>
              <div className={compact ? "flex items-center gap-2" : ""}>
                <div
                  className={
                    compact
                      ? "w-24 shrink-0 text-xs text-gray-600"
                      : "mt-2 flex items-center gap-1 text-xs text-gray-500"
                  }
                >
                  {compact ? (
                    <button
                      type="button"
                      aria-label={t("aidpKnowledge.graphOpenRelation", {
                        relation: title,
                        node: linkName(items[0].node),
                      })}
                      onClick={() => onRelation(items[0].edgeId)}
                      className="flex w-full items-center rounded py-1.5 text-left text-[var(--color-brand)] hover:bg-[var(--color-hover)]"
                    >
                      {relationLabel}
                    </button>
                  ) : (
                    relationLabel
                  )}
                  {!compact && (
                    <span className="rounded bg-gray-50 px-1 tabular-nums">
                      {items.length}
                    </span>
                  )}
                </div>
                {items.slice(0, size).map(({ node, edgeId }) => (
                  <div
                    className="flex min-w-0 flex-1 items-center"
                    key={edgeId}
                  >
                    {!compact && (
                      <Tooltip title={t("aidpKnowledge.graphEdgeDetailTitle")}>
                        <Button
                          type="text"
                          size="small"
                          aria-label={t("aidpKnowledge.graphOpenRelation", {
                            relation: title,
                            node: linkName(node),
                          })}
                          icon={<GitBranch size={14} />}
                          onClick={() => onRelation(edgeId)}
                        />
                      </Tooltip>
                    )}
                    <Tooltip
                      title={node.name === node.id ? node.type : node.name}
                      placement="left"
                    >
                      <button
                        type="button"
                        data-node-id={node.id}
                        disabled={node.id === nodeId}
                        onClick={() => onNavigate(node.id)}
                        className="flex min-w-0 w-full items-center gap-1 rounded px-1 py-1.5 text-left text-sm text-gray-900 hover:text-[var(--color-brand)] hover:bg-[var(--color-hover)] disabled:text-gray-500"
                      >
                        <span className="min-w-0 flex-1 truncate">
                          {linkName(node) ||
                            t("aidpKnowledge.graphUnnamedNode")}
                        </span>
                        {node.id !== nodeId && (
                          <ChevronRight size={14} aria-hidden />
                        )}
                      </button>
                    </Tooltip>
                  </div>
                ))}
              </div>
              {items.length > size && (
                <Button
                  type="link"
                  size="small"
                  onClick={() =>
                    setPageSizes((prev) => ({ ...prev, [key]: size + 20 }))
                  }
                >
                  {t("aidpKnowledge.graphShowMoreLinks", {
                    count: items.length - size,
                  })}
                </Button>
              )}
            </div>
          );
        })}
      </div>
      {sections.length > limit && (
        <Button
          block
          type="text"
          size="small"
          onClick={() => setLimit((current) => current + PREVIEW)}
        >
          {t("aidpKnowledge.graphMoreRelationTypes", {
            count: sections.length - limit,
          })}
        </Button>
      )}
    </section>
  );
}
