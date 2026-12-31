// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { Popover, Tag } from "antd";

import { aidpRelationName } from "@/ext_components/aidp/shared/utils/aidpRelationDisplay";
import type { AidpOntologyRelationEndpoint } from "@/ext_components/aidp/shared/types/ontology";
import styles from "@/ext_components/aidp/shared/styles/AidpOntologyTable.module.css";

export default function AidpRelationTags({
  relations,
}: {
  relations?: AidpOntologyRelationEndpoint[];
}) {
  if (!relations?.length) return <span className={styles.metadataMore}>—</span>;
  return (
    <Popover
      trigger={["hover", "focus"]}
      placement="topLeft"
      content={() => (
        <div className={styles.relationDetails}>
          {relations.map((item, index) => (
            <Tag key={item.entity_id ?? index}>{aidpRelationName(item)}</Tag>
          ))}
        </div>
      )}
    >
      <div tabIndex={0} className={styles.relationTrigger}>
        <Tag className={styles.metadataTag}>
          {aidpRelationName(relations[0])}
        </Tag>
        {relations.length > 1 && (
          <span className={styles.metadataMore}>+{relations.length - 1}</span>
        )}
      </div>
    </Popover>
  );
}
