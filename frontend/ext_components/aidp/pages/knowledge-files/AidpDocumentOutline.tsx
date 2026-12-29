// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Tree } from "antd";
import {
  DownOutlined,
  RightOutlined,
  UnorderedListOutlined,
} from "@ant-design/icons";
import type { DataNode } from "antd/es/tree";
import { useEffect, useMemo, useRef, useState, type Key } from "react";
import { useTranslation } from "react-i18next";

import type { AidpStructureNode } from "@/ext_components/aidp/shared/types/chunks";
import AidpOverflowText from "@/ext_components/aidp/shared/components/AidpOverflowText";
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
  const viewport = useRef<HTMLDivElement>(null);
  const followSelection = useRef<ResizeObserver | null>(null);
  const { roots, byId } = useMemo(() => {
    const byId = new Map(nodes.map((n) => [n.node_id, n]));
    const items = new Map<string, DataNode>(
      nodes.map((n) => [
        n.node_id,
        {
          key: n.node_id,
          title: (
            <AidpOverflowText>
              {n.title || t("aidpKnowledge.untitledSection")}
            </AidpOverflowText>
          ),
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
  const [expanded, setExpanded] = useState<Key[]>(() =>
    roots.map((root) => root.key)
  );

  useEffect(() => {
    if (!selected) return;
    const parents = new Set<string>();
    let parent = byId.get(selected)?.parent_id;
    while (parent && !parents.has(parent)) {
      parents.add(parent);
      parent = byId.get(parent)?.parent_id;
    }
    const frame = requestAnimationFrame(() =>
      setExpanded((keys) => {
        const added = [...parents].filter((key) => !keys.includes(key));
        return added.length ? [...keys, ...added] : keys;
      })
    );
    return () => cancelAnimationFrame(frame);
  }, [byId, selected]);

  useEffect(() => {
    const container = viewport.current;
    if (!container || !selected) return;
    // The selected row exists before the expansion finishes. The scroll
    // range grows over several frames, so keep following the tree's height.
    const tree = container.firstElementChild;
    const observer = new ResizeObserver(() => {
      const row = container.querySelector('[aria-selected="true"]');
      if (!row) return;
      const bounds = container.getBoundingClientRect();
      const item = row.getBoundingClientRect();
      if (item.top >= bounds.top && item.bottom <= bounds.bottom) return;
      container.scrollTop +=
        item.top - bounds.top - (container.clientHeight - item.height) / 2;
    });
    observer.observe(container);
    if (tree) observer.observe(tree);
    followSelection.current = observer;
    return () => {
      observer.disconnect();
      followSelection.current = null;
    };
  }, [selected]);

  return (
    <aside
      className={styles.outline}
      aria-label={t("aidpKnowledge.documentOutline")}
    >
      <h3>
        <UnorderedListOutlined aria-hidden />
        {t("aidpKnowledge.documentOutline")}
      </h3>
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
          onExpand={(keys) => {
            // Browsing another branch should not pull the list back.
            followSelection.current?.disconnect();
            setExpanded(keys);
          }}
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
