// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { useTranslation } from "react-i18next";
import { useDeployment } from "@/components/providers/deploymentProvider";
import {
  collectDroppedFilesProgressively,
  type AidpDroppedFile,
} from "../utils/aidpDropFiles";

interface AidpFileDropOptions {
  /** Called as soon as the drop is accepted, before folders finish reading. */
  onStart?: () => void;
  /** Whether folders are still being read. */
  onReadingChange?: (reading: boolean) => void;
}

export function useAidpFileDrop(
  onFiles: (files: AidpDroppedFile[]) => void,
  options?: AidpFileDropOptions
) {
  const { aidpPocMode } = useDeployment();
  const { message } = App.useApp();
  const { t } = useTranslation();

  return async (transfer: DataTransfer) => {
    try {
      await collectDroppedFilesProgressively(transfer, {
        onFoldersSkipped: aidpPocMode
          ? undefined
          : (count) =>
              message.warning(t("aidpKnowledge.foldersSkipped", { count })),
        onStart: options?.onStart,
        onInitialFiles: (files) => {
          if (files.length) onFiles(files);
        },
        onFiles: (files) => {
          if (files.length) onFiles(files);
        },
        onReadingChange: options?.onReadingChange,
      });
    } catch {
      options?.onReadingChange?.(false);
      message.error(t("aidpKnowledge.importReadFailed"));
    }
  };
}
