// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useRef, useState } from "react";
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
  const session = useRef(0);
  const [pending, setPending] = useState(0);

  // Directory readers can finish after the drawer has closed and reopened.
  const cancelDrops = () => {
    session.current++;
    setPending(0);
  };

  useEffect(
    () => () => {
      session.current++;
    },
    []
  );

  const handleDrop = async (transfer: DataTransfer, onStart?: () => void) => {
    const current = session.current;
    setPending((count) => count + 1);
    try {
      await collectDroppedFiles(
        transfer,
        (files) => {
          if (current === session.current) onFiles(files);
        },
        onStart,
        aidpPocMode
          ? undefined
          : (count) =>
              message.warning(t("aidpKnowledge.foldersSkipped", { count }))
      );
    } catch {
      if (current === session.current) {
        message.error(t("aidpKnowledge.importReadFailed"));
      }
    } finally {
      if (current === session.current) setPending((count) => count - 1);
    }
  };

  return { handleDrop, reading: pending > 0, cancelDrops };
}
