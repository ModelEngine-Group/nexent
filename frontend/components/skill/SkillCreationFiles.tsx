// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useState } from "react";
import { App, Button } from "antd";
import { Copy, Download } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { SkillFileContent } from "@/types/skill";
import SkillFileEditor, { useFileChanges } from "./SkillFileEditor";
import SkillFileTree from "./SkillFileTree";
import panel from "./skill-panel.module.css";

export default function SkillCreationFiles({
  files,
  onChange,
  onSaveDraft,
  savedRevision,
  disabled,
  selectedPath,
  fillAvailableHeight = false,
}: {
  files: SkillFileContent[];
  onChange: (files: SkillFileContent[]) => void;
  onSaveDraft?: () => boolean | Promise<boolean>;
  savedRevision?: number;
  disabled: boolean;
  selectedPath?: string;
  fillAvailableHeight?: boolean;
}) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const [lastRequestedPath, setLastRequestedPath] = useState(selectedPath);
  const [selected, setSelected] = useState(selectedPath || "SKILL.md");
  const changes = useFileChanges(savedRevision);
  const saveDraft = () => {
    if (disabled) return;
    const result = onSaveDraft?.() ?? true;
    if (result instanceof Promise) {
      void result.then((ok) => {
        if (!ok) message.error(t("skillChat.localSaveFailed"));
        else message.success(t("skillCreation.filesSaved"));
      });
      return;
    }
    if (!result) {
      message.error(t("skillChat.localSaveFailed"));
      return;
    }
    changes.saved();
    message.success(t("skillCreation.filesSaved"));
  };
  if (selectedPath !== lastRequestedPath) {
    setLastRequestedPath(selectedPath);
    if (selectedPath) setSelected(selectedPath);
  }
  const active = files.find((file) => file.path === selected) ?? files[0];
  const readable =
    active && active.status !== "unsupported" && active.status !== "read_error";
  const copy = async () => {
    if (!readable) return;
    try {
      await navigator.clipboard.writeText(active.content);
      message.success(t("common.copied"));
    } catch {
      message.error(t("agentUsageGuide.copyFailed"));
    }
  };
  const download = () => {
    if (!readable) return;
    const url = URL.createObjectURL(
      new Blob([active.content], { type: "text/plain;charset=utf-8" })
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = active.path.split("/").pop() || "file.txt";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  };
  return (
    <div
      className={`${panel.panel} ${fillAvailableHeight ? "min-h-0 flex-1" : "h-[460px]"}`}
    >
      <SkillFileTree
        files={files}
        activePath={active?.path}
        disabled={disabled}
        onSelect={setSelected}
        onAdd={(file) => onChange([...files, file])}
      />
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <div className={`${panel.toolbar} flex-wrap !gap-1`}>
          <span className="min-w-0 flex-1 truncate" title={active?.path}>
            {active && changes.originals.has(active.path) && (
              <span
                className="text-primary"
                aria-label={t("skillCreation.modified")}
              >
                ●{" "}
              </span>
            )}
            {active?.path}
          </span>
          {active?.path === "SKILL.md" && (
            <span className="rounded bg-primary/10 px-1.5 text-body-1 text-primary">
              {t("skillRepository.detail.entryFile")}
            </span>
          )}
          <Button
            type="text"
            size="small"
            disabled={!readable}
            icon={<Copy size={14} />}
            aria-label={t("common.copy")}
            onClick={copy}
          />
          <Button
            type="text"
            size="small"
            disabled={!readable}
            icon={<Download size={14} />}
            aria-label={t("skillRepository.detail.downloadFile")}
            onClick={download}
          />
        </div>
        <div className="min-h-0 flex-1 overflow-hidden">
          {!readable ? (
            <p>
              {t(
                active?.status === "read_error"
                  ? "skillManagement.detail.fileReadFailed"
                  : "skillManagement.detail.filePreviewUnsupported"
              )}
            </p>
          ) : (
            <SkillFileEditor
              key={active.path}
              content={active.content}
              disabled={disabled}
              onSave={saveDraft}
              onChange={(content) => {
                changes.markChange(active.path, active.content, content);
                onChange(
                  files.map((file) =>
                    file.path === active.path ? { ...file, content } : file
                  )
                );
              }}
            />
          )}
        </div>
      </div>
    </div>
  );
}
