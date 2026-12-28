// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Tree } from "antd";
import { DownOutlined, RightOutlined } from "@ant-design/icons";
import type { DataNode } from "antd/es/tree";
import { useEffect, useMemo, useRef, useState, type Key } from "react";
import { useTranslation } from "react-i18next";

import type { AidpStructureNode } from "@/ext_components/aidp/shared/types/chunks";
import styles from "./AidpSemanticChunks.module.css";

interface Props {
  nodes: AidpStructureNode[];
  selected?: string;
  disabled: boolean;
  onSelect: (node: AidpStructureNode) => void;
}

export default function AidpDocumentOutline({
  nodes,
  selected,
  disabled,
  onSelect,
}: Props) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState<Key[]>([]);
  const viewport = useRef<HTMLDivElement>(null);
  const { roots, byId } = useMemo(() => {
    const byId = new Map(nodes.map((n) => [n.node_id, n]));
    const items = new Map<string, DataNode>(
      nodes.map((n) => [
        n.node_id,
        {
          key: n.node_id,
          title: n.title || t("aidpKnowledge.untitledSection"),
        },
      ])
    );
    const roots: DataNode[] = [];
    nodes.forEach((n) => {
      const item = items.get(n.node_id)!;
      const parent = n.parent_id && items.get(n.parent_id);
      if (parent) (parent.children ??= []).push(item);
      else roots.push(item);
    });
    return { roots, byId };
  }, [nodes, t]);

  useEffect(() => {
    if (!selected) return;
    const parents = new Set<string>();
    let parent = byId.get(selected)?.parent_id;
    while (parent && !parents.has(parent)) {
      parents.add(parent);
      parent = byId.get(parent)?.parent_id;
    }
    const frame = requestAnimationFrame(() =>
      setExpanded((keys) => Array.from(new Set([...keys, ...parents])))
    );
    return () => cancelAnimationFrame(frame);
  }, [byId, selected]);

  useEffect(() => {
    if (!selected) return;
    const item = viewport.current?.querySelector('[aria-selected="true"]');
    item?.scrollIntoView({
      block: "nearest",
      inline: "nearest",
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches
        ? "instant"
        : "smooth",
    });
  }, [selected, expanded]);

  return (
    <aside
      className={styles.outline}
      aria-label={t("aidpKnowledge.documentOutline")}
    >
      <h3>{t("aidpKnowledge.documentOutline")}</h3>
      <div ref={viewport} className={styles.outlineTree}>
        <Tree
          blockNode
          switcherIcon={({ expanded }) =>
            expanded ? <DownOutlined /> : <RightOutlined />
          }
          motion={null}
          showLine={{ showLeafIcon: false }}
          disabled={disabled}
          treeData={roots}
          expandedKeys={expanded}
          onExpand={setExpanded}
          selectedKeys={selected ? [selected] : []}
          onSelect={(_, info) => {
            const node = byId.get(String(info.node.key));
            if (node) onSelect(node);
          }}
        />
      </div>
    </aside>
  );
}
