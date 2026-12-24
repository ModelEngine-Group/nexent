// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App, Button } from "antd";
import { createElement, useRef } from "react";
import { useTranslation } from "react-i18next";
import type { SkillFileContent, SkillFormData } from "@/types/skill";
import type { GrantDraft } from "@/types/resourceGrant";

type Fields = Partial<SkillFormData> & {
  grant?: GrantDraft | null;
  tag_value_ids?: number[];
};

const sortedIds = (ids: number[] = []) => [...ids].sort().join(",");

function metadata(fields: Fields) {
  return JSON.stringify([
    fields.name ?? "",
    fields.description ?? "",
    fields.grant ?? null,
  ]);
}

export function useSkillDiscard() {
  const { modal, message } = App.useApp();
  const { t } = useTranslation("common");
  const saved = useRef<{
    info: string;
    tags: string;
    files: SkillFileContent[];
  } | null>(null);

  // File updates replace entries, so retaining the list avoids copying large files.
  const checkpoint = (fields: Fields, files: SkillFileContent[]) => {
    saved.current = {
      info: metadata(fields),
      tags: sortedIds(fields.tag_value_ids),
      files,
    };
  };

  const hasChanges = (fields: Fields, files: SkillFileContent[]) => {
    const original = saved.current;
    if (!original) return false;
    return (
      original.info !== metadata(fields) ||
      original.tags !== sortedIds(fields.tag_value_ids) ||
      original.files.length !== files.length ||
      files.some((file, index) => {
        const before = original.files[index];
        return before.path !== file.path || before.content !== file.content;
      })
    );
  };

  const checkpointTags = (ids: number[]) => {
    if (saved.current) saved.current.tags = sortedIds(ids);
  };

  const confirmDiscard = (
    onDiscard: () => void | Promise<void>,
    zIndex: number,
    keep: () => Promise<boolean>
  ) => {
    const dialog = modal.confirm({
      title: t("skillDraft.closeTitle"),
      content: t("skillDraft.closeText"),
      okText: t("skillDraft.discard"),
      closable: { "aria-label": t("common.close") },
      focusable: { autoFocusButton: "cancel" },
      okButtonProps: { danger: true, type: "default" },
      centered: true,
      width: 480,
      zIndex: zIndex + 100,
      onOk: onDiscard,
      footer: (_, { OkBtn }) => [
        createElement(OkBtn, { key: "discard" }),
        createElement(
          Button,
          {
            key: "keep",
            type: "primary",
            onClick: async () => {
              if (await keep()) dialog.destroy();
              else message.error(t("skillChat.localSaveFailed"));
            },
          },
          t("skillDraft.keep")
        ),
      ],
    });
  };

  return { checkpoint, checkpointTags, hasChanges, confirmDiscard };
}
