// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useTranslation } from "react-i18next";
import {
  TrajectoryModelTable,
  TrajectoryModelText,
} from "./TrajectoryModelTable";
import type { PreviewRow } from "./modelPreviewPages";

export function TrajectoryModelPreview({
  rows,
  name,
}: {
  rows: PreviewRow[];
  name: string;
}) {
  const { t } = useTranslation();
  return (
    <TrajectoryModelTable
      rows={rows}
      name={name}
      renderValue={(row) => (
        <>
          {row.kind === "markdown" ? (
            <TrajectoryModelText text={row.text} />
          ) : row.kind === "plain" ? (
            <pre className="whitespace-pre-wrap">
              <code>{row.text}</code>
            </pre>
          ) : (
            <code>{row.text}</code>
          )}
          {!!row.nonTextParts && (
            <div>
              {t("trajectory.modelInputNonText", { count: row.nonTextParts })}
            </div>
          )}
          {!!row.toolCalls && (
            <div>
              {t("trajectory.modelInputToolCalls", { count: row.toolCalls })}
            </div>
          )}
        </>
      )}
    />
  );
}
