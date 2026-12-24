// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { ApartmentOutlined } from "@ant-design/icons";
import { Button, Tooltip } from "antd";
import { useParams } from "next/navigation";
import { useTranslation } from "react-i18next";

export default function ChunkGraphLink({
  kb,
  id,
}: {
  kb: string;
  id?: string | null;
}) {
  const { t } = useTranslation();
  const locale = useParams()?.locale || "zh";
  if (!id) return null;
  const label = t("aidpKnowledge.chunkViewGraph");
  const search = new URLSearchParams({ kb, tab: "graph", chunk: id });
  return (
    <Tooltip title={label}>
      <Button
        type="text"
        size="small"
        aria-label={label}
        icon={<ApartmentOutlined />}
        href={`/${locale}/knowledges/detail?${search}`}
        target="_blank"
        rel="noopener noreferrer"
      />
    </Tooltip>
  );
}
