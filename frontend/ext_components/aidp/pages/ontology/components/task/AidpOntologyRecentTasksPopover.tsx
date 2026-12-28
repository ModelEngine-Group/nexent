// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React from "react";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import { Spin } from "antd";

import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";
import aidpOntologyService from "@/ext_components/aidp/shared/services/aidpOntologyService";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import {
  ONTOLOGY_TASK_STATUS_COLOR,
  ONTOLOGY_TASK_TYPES,
  ontologyTaskStatus,
  ontologyTaskTypeLabel,
} from "@/ext_components/aidp/shared/utils/aidpOntologyTasks";
import styles from "./AidpOntologyRecentTasksPopover.module.css";

const RECENT_TASK_COUNT = 5;

interface AidpOntologyRecentTasksPopoverProps {
  open: boolean;
  onViewAll: () => void;
}

const AidpOntologyRecentTasksPopover: React.FC<
  AidpOntologyRecentTasksPopoverProps
> = ({ open, onViewAll }) => {
  const { t, i18n } = useTranslation();
  const scope = useAidpQueryScope();
  const tasksQuery = useQuery({
    queryKey: [
      ...scope.key,
      "ontology-task-center",
      "recent",
      i18n.language,
      RECENT_TASK_COUNT,
    ],
    queryFn: ({ signal }) =>
      aidpOntologyService.listTasks(
        1,
        RECENT_TASK_COUNT,
        ONTOLOGY_TASK_TYPES,
        signal
      ),
    enabled: scope.enabled && open,
    retry: false,
    staleTime: 0,
  });

  const tasks = tasksQuery.data?.value ?? [];
  const errorMessage = tasksQuery.isError
    ? getAidpErrorMessage(
        tasksQuery.error,
        t,
        t("aidpKnowledge.ontologyTaskLoadFailed")
      )
    : undefined;

  return (
    <div className={styles.card}>
      <div className={styles.title}>
        {t("aidpKnowledge.ontologyTaskRecentTitle")}
      </div>
      {tasksQuery.isLoading ? (
        <div className={styles.state}>
          <Spin size="small" />
        </div>
      ) : errorMessage ? (
        <div className={styles.error} role="alert">
          {errorMessage}
        </div>
      ) : tasks.length === 0 ? (
        <div className={styles.state}>
          {t("aidpKnowledge.ontologyTaskRecentEmpty")}
        </div>
      ) : (
        <div className={styles.list}>
          {tasks.map((task, index) => {
            const status = ontologyTaskStatus(task.status);
            const progress = task.progress ?? 0;
            return (
              <div
                key={task.task_id ?? `${task.task_type ?? "task"}-${index}`}
                className={styles.item}
              >
                <div className={styles.itemLine}>
                  <span className={styles.itemName}>
                    {ontologyTaskTypeLabel(t, task.task_type)}
                  </span>
                  <span className={styles.itemId}>
                    (
                    {t("aidpKnowledge.ontologyTaskInlineId", {
                      id: task.task_id ?? "—",
                    })}
                    )
                  </span>
                  <span className={styles.percent}>{progress}%</span>
                </div>
                <span
                  className={styles.track}
                  role="progressbar"
                  aria-label={t(`aidpKnowledge.ontologyTaskStatus.${status}`)}
                  aria-valuenow={progress}
                >
                  <span
                    className={styles.bar}
                    style={{
                      width: `${Math.min(100, Math.max(0, progress))}%`,
                      background: ONTOLOGY_TASK_STATUS_COLOR[status],
                    }}
                  />
                </span>
              </div>
            );
          })}
        </div>
      )}
      <button type="button" className={styles.viewAll} onClick={onViewAll}>
        {t("aidpKnowledge.ontologyTaskViewAll")}
      </button>
    </div>
  );
};

export default AidpOntologyRecentTasksPopover;
