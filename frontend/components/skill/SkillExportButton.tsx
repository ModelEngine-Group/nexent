// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App, Button } from "antd";
import { Download } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

interface SkillExportButtonProps {
  name: string;
  loadArchive: () => Blob | Promise<Blob>;
  disabled?: boolean;
  unavailable?: boolean;
  title?: string;
}

export default function SkillExportButton({
  name,
  loadArchive,
  disabled,
  unavailable,
  title,
}: SkillExportButtonProps) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const [loading, setLoading] = useState(false);

  const download = async () => {
    setLoading(true);
    try {
      const archive = await loadArchive();
      const url = URL.createObjectURL(archive);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${name.replace(/[\\/:*?"<>|]/g, "_").trim() || "skill"}.zip`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch {
      message.error(t("skillRepository.detail.exportFailed"));
    } finally {
      setLoading(false);
    }
  };

  return (
    <Button
      icon={<Download size={16} aria-hidden />}
      loading={loading}
      disabled={disabled || unavailable}
      title={
        unavailable ? t("skillRepository.detail.exportUnavailable") : title
      }
      onClick={() => void download()}
    >
      {t("skillRepository.detail.exportZip")}
    </Button>
  );
}
