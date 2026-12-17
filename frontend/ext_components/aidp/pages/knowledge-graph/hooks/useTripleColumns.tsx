// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { useTranslation } from "react-i18next";
import { Tag, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import { ArrowLeftOutlined, ArrowRightOutlined } from "@ant-design/icons";

import type {
  AidpGraphMappingRecord,
  AidpGraphOrdinaryTripleRecord,
  AidpGraphTerminologyRecord,
} from "@/ext_components/aidp/shared/types/graph";
import { useGraphRelationNames } from "./useGraphRelationNames";

const DASH = "—";

function NameCell({
  name,
  code,
  badge,
}: {
  name: string | null;
  code?: string | null;
  badge?: string;
}) {
  return (
    <div className="min-w-0">
      <div className="flex min-w-0 items-center gap-1.5">
        {badge && <Tag className="m-0 shrink-0">{badge}</Tag>}
        <span className="truncate" title={name || undefined}>
          {name || DASH}
        </span>
      </div>
      {code && (
        <div className="mt-0.5 truncate text-xs text-gray-500" title={code}>
          {code}
        </div>
      )}
    </div>
  );
}

/** Keep optional columns stable while filtering the current page. */
export function useTripleColumns(
  terminologyRows: AidpGraphTerminologyRecord[],
  ordinaryRows: AidpGraphOrdinaryTripleRecord[],
  mappingRows: AidpGraphMappingRecord[],
  aliasEdges: boolean
) {
  const { t } = useTranslation();
  const relations = useGraphRelationNames();
  const standardLabel = t("aidpKnowledge.graphMappingStandard");
  const aliasLabel = t("aidpKnowledge.graphMappingEntity");
  const renderRelation = (value: string | null) =>
    value ? (
      <Tooltip title={relations.full(value)}>
        <span className="block truncate">{relations.label(value)}</span>
      </Tooltip>
    ) : (
      DASH
    );
  const relationColumn = {
    title: t("aidpKnowledge.graphTripleRelation"),
    dataIndex: "relation",
    key: "relation",
    width: 150,
    render: renderRelation,
  };
  const termColumn = (side: "source" | "target", title: string) => ({
    title,
    key: side,
    width: 240,
    render: (_: unknown, record: AidpGraphTerminologyRecord) => {
      const term = record[side];
      const badge = record.standard_side
        ? record.standard_side === side
          ? standardLabel
          : aliasLabel
        : undefined;
      return <NameCell name={term.term} code={term.term_code} badge={badge} />;
    },
  });
  const terminology: ColumnsType<AidpGraphTerminologyRecord> = [
    termColumn("source", t("aidpKnowledge.graphTripleSourceTerm")),
    relationColumn,
    termColumn("target", t("aidpKnowledge.graphTripleTargetTerm")),
  ];

  if (terminologyRows.some((row) => row.group_id)) {
    terminology.push({
      title: t("aidpKnowledge.graphTripleGroupId"),
      key: "group_id",
      dataIndex: "group_id",
      width: 130,
      ellipsis: true,
      render: (group: string | null) => group || DASH,
    });
  }
  const nodeTypes = new Map([
    ["entity", t("aidpKnowledge.graphNodeEntity")],
    ["original_text", t("aidpKnowledge.graphNodeChunk")],
    ["event", t("aidpKnowledge.graphNodeEvent")],
  ]);
  const nodeColumn = (side: "source" | "target", title: string) => ({
    title,
    key: side,
    width: 240,
    render: (_: unknown, record: AidpGraphOrdinaryTripleRecord) => (
      <NameCell
        name={record[side]}
        badge={nodeTypes.get(
          record[side === "source" ? "source_type" : "target_type"] ?? ""
        )}
      />
    ),
  });
  const ordinary: ColumnsType<AidpGraphOrdinaryTripleRecord> = [
    nodeColumn("source", t("aidpKnowledge.graphSourceObject")),
    relationColumn,
    nodeColumn("target", t("aidpKnowledge.graphTargetObject")),
  ];
  if (ordinaryRows.some((row) => row.weight != null)) {
    ordinary.push({
      title: t("aidpKnowledge.graphWeight"),
      dataIndex: "weight",
      key: "weight",
      width: 100,
      render: (weight: number | null) =>
        weight == null ? (
          DASH
        ) : (
          <span className="block truncate tabular-nums" title={String(weight)}>
            {weight}
          </span>
        ),
    });
  }
  if (ordinaryRows.some((row) => row.chunk_ids?.length)) {
    ordinary.push({
      title: t("aidpKnowledge.graphTripleChunkIds"),
      key: "chunks",
      width: 200,
      render: (_, { chunk_ids: ids }) =>
        !ids?.length ? (
          DASH
        ) : (
          <Tooltip title={<span className="break-all">{ids.join(", ")}</span>}>
            <span className="flex items-center gap-1">
              <span className="truncate">{ids[0]}</span>
              {ids.length > 1 && (
                <Tag className="m-0 shrink-0">+{ids.length - 1}</Tag>
              )}
            </span>
          </Tooltip>
        ),
    });
  }

  // AliasMappings/Query supplies roles directly, but no directed graph edge.
  const unknown = (row: AidpGraphMappingRecord) =>
    aliasEdges && row.direction_known === false;
  const roleCell = (row: AidpGraphMappingRecord) => ({
    colSpan: unknown(row) ? 0 : 1,
  });
  const mappings: ColumnsType<AidpGraphMappingRecord> = [
    {
      title: standardLabel,
      key: "standard",
      width: 220,
      onCell: (row) => ({ colSpan: unknown(row) ? 3 : 1 }),
      render: (_, row) =>
        unknown(row) ? (
          <div className="flex items-center gap-2">
            <Tag className="m-0">
              {t("aidpKnowledge.graphUnknownDirection")}
            </Tag>
            <span className="truncate" title={row.source}>
              {row.source || row.entity || DASH}
            </span>
            <ArrowRightOutlined />
            <span className="truncate" title={row.target}>
              {row.target || row.standard || DASH}
            </span>
          </div>
        ) : (
          <NameCell name={row.standard} code={row.standard_code} />
        ),
    },
  ];
  if (aliasEdges) {
    mappings.push({
      title: t("aidpKnowledge.graphMappingDirection"),
      key: "direction",
      width: 120,
      align: "center",
      onCell: roleCell,
      render: (_, row) => {
        if (!row.standard_side) return DASH;
        const forward = row.standard_side === "source";
        const label = forward
          ? t("aidpKnowledge.graphStandardToAlias")
          : t("aidpKnowledge.graphAliasToStandard");
        return (
          <Tooltip title={label}>
            {forward ? (
              <ArrowRightOutlined aria-label={label} />
            ) : (
              <ArrowLeftOutlined aria-label={label} />
            )}
          </Tooltip>
        );
      },
    });
  }
  mappings.push({
    title: aliasLabel,
    key: "entity",
    width: 200,
    onCell: roleCell,
    render: (_, row) => <NameCell name={row.entity} />,
  });
  if (mappingRows.some((row) => row.score != null)) {
    mappings.push({
      title: t("aidpKnowledge.graphMappingScore"),
      key: "score",
      dataIndex: "score",
      width: 100,
      render: (score: number | null) => score ?? DASH,
    });
  }
  if (mappingRows.some((row) => row.is_confirmed != null)) {
    mappings.push({
      title: t("aidpKnowledge.graphMappingConfirmed"),
      key: "confirmed",
      dataIndex: "is_confirmed",
      width: 110,
      render: (confirmed: boolean | null) =>
        confirmed == null
          ? DASH
          : confirmed
            ? t("aidpKnowledge.graphConfirmed")
            : t("aidpKnowledge.graphUnconfirmed"),
    });
  }
  if (mappingRows.some((row) => row.confirm_source || row.confrim_source)) {
    mappings.push({
      title: t("aidpKnowledge.graphMappingConfirmSource"),
      key: "confirm_source",
      width: 130,
      render: (_, row) => {
        const source = row.confirm_source || row.confrim_source;
        if (source === "manual") return t("aidpKnowledge.graphManualSource");
        if (source === "auto") return t("aidpKnowledge.graphAutoSource");
        return source || DASH;
      },
    });
  }
  return { terminology, ordinary, mappings, renderRelation };
}
