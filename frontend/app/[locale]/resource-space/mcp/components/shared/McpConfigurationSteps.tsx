// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import ResourceConfigurationSteps from "@/components/common/ResourceConfigurationSteps";
import { useTranslation } from "react-i18next";

export default function McpConfigurationSteps({
  current,
}: {
  current: number;
}) {
  const { t } = useTranslation("common");

  return (
    <ResourceConfigurationSteps
      current={current}
      configurationTitle={t("mcpTools.addModal.configureStep")}
      groupsTitle={t("mcpTools.addModal.groupsStep")}
    />
  );
}
