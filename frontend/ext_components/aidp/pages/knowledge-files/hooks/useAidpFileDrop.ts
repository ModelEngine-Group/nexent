// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { useTranslation } from "react-i18next";
import { useDeployment } from "@/components/providers/deploymentProvider";
import {
  collectDroppedFiles,
  type AidpDroppedFile,
} from "../utils/aidpDropFiles";

export function useAidpFileDrop(onFiles: (files: AidpDroppedFile[]) => void) {
  const { aidpPocMode } = useDeployment();
  const { message } = App.useApp();
  const { t } = useTranslation();

  return async (transfer: DataTransfer) => {
    try {
      const files = await collectDroppedFiles(
        transfer,
        aidpPocMode
          ? undefined
          : (count) =>
              message.warning(t("aidpKnowledge.foldersSkipped", { count }))
      );
      if (files.length) onFiles(files);
    } catch {
      message.error(t("aidpKnowledge.importReadFailed"));
    }
  };
}
