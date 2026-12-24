// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React from "react";

import AidpOntologyMetadataFields from "./AidpOntologyMetadataFields";
import styles from "./AidpOntologyMetadataTab.module.css";

interface AidpOntologyMetadataTabProps {
  domainId: string;
  onChanged: () => void;
  autoOpenCreate?: boolean;
}

const AidpOntologyMetadataTab: React.FC<AidpOntologyMetadataTabProps> = ({
  domainId,
  onChanged,
  autoOpenCreate = false,
}) => {
  return (
    <div className={styles.container}>
      <div className={styles.body}>
        <AidpOntologyMetadataFields
          domainId={domainId}
          onChanged={onChanged}
          autoOpenCreate={autoOpenCreate}
        />
      </div>
    </div>
  );
};

export default AidpOntologyMetadataTab;
