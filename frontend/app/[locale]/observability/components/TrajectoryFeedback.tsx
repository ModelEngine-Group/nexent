// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Alert, Button } from "antd";
import { useTranslation } from "react-i18next";
import type { Coverage } from "@/types/trajectory";

export function TrajectoryError({
  error,
  retry,
}: {
  error: unknown;
  retry: () => void;
}) {
  const { t } = useTranslation();
  const code =
    error && typeof error === "object" && "code" in error
      ? String(error.code)
      : "query_unavailable";
  return (
    <Alert
      type="error"
      showIcon
      title={t(`trajectory.errors.${code}`, {
        defaultValue: t("trajectory.errors.query_unavailable"),
      })}
      action={<Button onClick={retry}>{t("trajectory.retry")}</Button>}
    />
  );
}

