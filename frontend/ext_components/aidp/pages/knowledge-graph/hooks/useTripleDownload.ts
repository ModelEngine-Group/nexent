// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import {
  useIsMutating,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import dayjs from "dayjs";
import { ApiError } from "@/services/api";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import type {
  AidpGraphTripleItem,
  TripleSheetGroup,
} from "@/ext_components/aidp/shared/types/graph";
import { getTripleErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";

type Download = "template" | "all" | "selected" | "failed" | "remaining";
export function useTripleDownload(
  id: string,
  name: string,
  group: TripleSheetGroup,
  label: string
) {
  const { message } = App.useApp();
  const { t, i18n } = useTranslation();
  const client = useQueryClient();
  const scope = useAidpQueryScope();
  const mutationKey = [...scope.key, "triple-export", id, group];
  const filter = { mutationKey: [...mutationKey, "all"] };
  const exporting = useIsMutating(filter) > 0;
  const run = async ({
    kind,
    rows,
  }: {
    kind: Download;
    rows: AidpGraphTripleItem[];
  }) => {
    try {
      const language = i18n.language?.startsWith("en") ? "en" : "zh";
      const blob = await aidpKnowledgeService.exportGraphTriples(id, {
        group,
        language,
        ...(kind === "all" || kind === "template"
          ? { scope: kind }
          : { scope: "rows", items: rows }),
      });
      const filename =
        kind === "template"
          ? t("aidpKnowledge.graphSheetTemplateName", { type: label })
          : [
              name,
              label,
              t("aidpKnowledge.graphSheetFile." + kind, { count: rows.length }),
              dayjs().format("YYYYMMDD"),
            ]
              .filter(Boolean)
              .join("_");
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename.replace(/[\\/:*?"<>|]/g, "_") + ".xlsx";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      const reason = e instanceof ApiError ? e.details?.reason : undefined;
      message.error(
        reason === "overflow" || reason === "incomplete"
          ? t("aidpKnowledge.graphSheetError." + reason)
          : getTripleErrorMessage(e, t("aidpKnowledge.graphSheetExportError"))
      );
    }
  };
  const all = useMutation({
    ...filter,
    mutationFn: run,
    retry: false,
    gcTime: 0,
  });
  const request = useMutation({ mutationFn: run, retry: false, gcTime: 0 });
  return {
    downloading: exporting
      ? "all"
      : request.isPending
        ? request.variables.kind
        : undefined,
    download(kind: Download, rows: AidpGraphTripleItem[] = []) {
      if (request.isPending || (kind === "all" && client.isMutating(filter)))
        return;
      (kind === "all" ? all : request).mutate({ kind, rows });
    },
  };
}
