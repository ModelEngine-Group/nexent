// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Button, Popover, Tag } from "antd";
import {
  CircleHelp,
  FileCode,
  FileSpreadsheet,
  FileText,
  Info,
} from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  KNOWLEDGE_BASE_MAX_FILE_SIZE_MB,
  KNOWLEDGE_BASE_UPLOAD_FORMAT_GROUPS,
} from "@/const/knowledgeBase";

const groupIcons = {
  documents: FileText,
  spreadsheets: FileSpreadsheet,
  text: FileCode,
};

export default function UploadFormatsPopover() {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const formatCount = KNOWLEDGE_BASE_UPLOAD_FORMAT_GROUPS.reduce(
    (count, group) => count + group.formats.length,
    0
  );
  const title = t("knowledgeBase.upload.formats.title");

  return (
    <Popover
      trigger="click"
      placement="bottomRight"
      open={open}
      onOpenChange={setOpen}
      content={
        <div className="w-80 max-w-[calc(100vw-56px)] space-y-3">
          <div className="border-b border-[var(--color-border-separator)] pb-2">
            <h3 className="font-medium">{title}</h3>
            <p className="text-xs text-[var(--color-text-secondary)]">
              {t("knowledgeBase.upload.formats.count", { count: formatCount })}
              {" · "}
              {t("knowledgeBase.upload.fileSizeLimit", {
                limit: KNOWLEDGE_BASE_MAX_FILE_SIZE_MB,
              })}
            </p>
          </div>
          {KNOWLEDGE_BASE_UPLOAD_FORMAT_GROUPS.map(({ key, formats }) => {
            const Icon = groupIcons[key];
            return (
              <section key={key} className="space-y-1">
                <h4 className="flex items-center gap-1.5 text-xs text-[var(--color-text-secondary)]">
                  <Icon size={14} aria-hidden />
                  {t(`knowledgeBase.upload.formats.${key}`)}
                </h4>
                <div className="flex flex-wrap gap-1">
                  {formats.map(({ label, extensions }) => (
                    <Tag key={label} className="!m-0">
                      {label === "plainText"
                        ? t("knowledgeBase.upload.formats.plainText")
                        : label}{" "}
                      <span className="font-mono text-[var(--color-text-secondary)]">
                        {extensions.join(" ")}
                      </span>
                    </Tag>
                  ))}
                </div>
              </section>
            );
          })}
          <p className="flex items-start gap-2 border-t border-[var(--color-border-separator)] pt-2 text-xs leading-relaxed text-[var(--color-text-secondary)]">
            <Info size={14} className="mt-0.5 shrink-0" aria-hidden />
            {t("knowledgeBase.upload.formats.scannedPdf")}
          </p>
        </div>
      }
    >
      <Button
        type="text"
        size="small"
        shape="circle"
        className="ml-1"
        icon={<CircleHelp size={16} aria-hidden />}
        aria-label={title}
        aria-expanded={open}
        onKeyDown={(event) => {
          if (event.key === "Escape") setOpen(false);
        }}
      />
    </Popover>
  );
}
