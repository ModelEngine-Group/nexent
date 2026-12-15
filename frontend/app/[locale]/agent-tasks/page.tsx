// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useTranslation } from "react-i18next";
import {
  Button,
  Drawer,
  Dropdown,
  Form,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import type { FilterDropdownProps } from "antd/es/table/interface";
import type { TableProps } from "antd";
import type { MenuProps } from "antd";
import {
  CalendarClock,
  ChevronDown,
  ChevronRight,
  Eye,
  EyeOff,
  History,
  LoaderCircle,
  MessageCirclePlus,
  MoreHorizontal,
  Pause,
  Pencil,
  Play,
  RefreshCw,
  Search,
  Square,
  Trash2,
} from "lucide-react";

import { agentAutomationService } from "@/services/agentAutomationService";
import AutomationDateTimePicker from "@/features/agentAutomation/components/AutomationDateTimePicker";
import { AUTOMATION_LIST_UPDATED_EVENT } from "@/features/agentAutomation/confirmationEvent";
import {
  getAutomationErrorMessage,
  translateAutomationErrorCode,
} from "@/features/agentAutomation/errorMessage";
import { stripAnsiControlSequences } from "@/lib/ansi";
import { formatDateTimeLocale } from "@/lib/date";
import type { ApiMessage } from "@/types/conversation";
import type {
  AgentAutomationRun,
  AgentAutomationTask,
  AutomationTaskListStatus,
  UpdateAutomationTaskPayload,
} from "@/types/agentAutomation";

const statusColor: Record<string, string> = {
  ACTIVE: "blue",
  ENABLED: "blue",
  RUNNING: "green",
  PAUSED: "gold",
  PAUSED_BY_SYSTEM: "red",
  COMPLETED: "blue",
};

const taskStatusFilters = [
  "DRAFT",
  "ENABLED",
  "RUNNING",
  "PAUSED",
  "PAUSED_BY_SYSTEM",
  "COMPLETED",
];
const DEFAULT_TASK_PAGE_SIZE = 20;
const DEFAULT_RUN_PAGE_SIZE = 10;

function CompactSearchFilter({
  value,
  onChange,
  placeholder,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
}) {
  return (
    <div className="p-2" onKeyDown={(event) => event.stopPropagation()}>
      <Input
        autoFocus
        allowClear
        className="w-56"
        prefix={<Search size={14} className="text-gray-400" aria-hidden />}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}

function CompactStatusFilter({
  currentValue,
  onChange,
  close,
  allLabel,
  options,
}: {
  currentValue: string;
  onChange: (value: string) => void;
  close: FilterDropdownProps["close"];
  allLabel: string;
  options: Array<{ label: string; value: string }>;
}) {
  const items = [{ label: allLabel, value: "" }, ...options];

  return (
    <div className="min-w-36 p-1">
      {items.map((item) => {
        const selected = currentValue === item.value;
        return (
          <button
            key={item.value || "all"}
            type="button"
            className={`block w-full rounded px-3 py-2 text-left text-sm transition-colors ${
              selected
                ? "bg-blue-50 font-medium text-blue-600"
                : "text-gray-700 hover:bg-gray-50"
            }`}
            onClick={() => {
              onChange(item.value);
              close();
            }}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}

interface TaskFormValues {
  title: string;
  instruction: string;
  mode: "ONCE" | "RECURRING";
  rule_type: "INTERVAL" | "CRON";
  start_at: Dayjs;
  cron_expr?: string;
  interval_seconds?: number;
  timeout_seconds?: number;
}

function buildPatchPayload(
  values: TaskFormValues
): UpdateAutomationTaskPayload {
  const mode = values.mode;
  const startAt = values.start_at.toISOString();
  const timezone =
    Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai";
  const scheduleTrigger =
    mode === "ONCE"
      ? {
          mode: "ONCE" as const,
          rule_type: "AT" as const,
          timezone,
          start_at: startAt,
          max_fire_count: 1,
        }
      : values.rule_type === "INTERVAL"
        ? {
            mode: "RECURRING" as const,
            rule_type: "INTERVAL" as const,
            timezone,
            start_at: startAt,
            interval_seconds: values.interval_seconds,
          }
        : {
            mode: "RECURRING" as const,
            rule_type: "CRON" as const,
            timezone,
            start_at: startAt,
            cron_expr: values.cron_expr,
          };

  return {
    title: values.title,
    instruction: values.instruction,
    schedule_trigger: scheduleTrigger,
    timeout_seconds: values.timeout_seconds || 1800,
  };
}

function taskToFormValues(task: AgentAutomationTask) {
  const trigger = task.schedule_config;
  return {
    title: task.title,
    agent_id: task.agent_id,
    instruction: task.instruction,
    mode: trigger.mode,
    rule_type: trigger.rule_type === "AT" ? "CRON" : trigger.rule_type,
    start_at: dayjs(trigger.start_at),
    cron_expr: trigger.cron_expr || "0 9 * * *",
    interval_seconds: trigger.interval_seconds || 3600,
    timeout_seconds: task.timeout_seconds || 1800,
  };
}

export default function AgentTasksPage() {
  const router = useRouter();
  const params = useParams<{ locale: string }>();
  const { t, i18n } = useTranslation("common");
  const [tasks, setTasks] = useState<AgentAutomationTask[]>([]);
  const [taskTotal, setTaskTotal] = useState(0);
  const [taskPage, setTaskPage] = useState(1);
  const [taskPageSize, setTaskPageSize] = useState(DEFAULT_TASK_PAGE_SIZE);
  const [loading, setLoading] = useState(false);
  const [taskNameSearch, setTaskNameSearch] = useState("");
  const [agentNameSearch, setAgentNameSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<
    AutomationTaskListStatus | undefined
  >();
  const [modalOpen, setModalOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [selectedTask, setSelectedTask] = useState<AgentAutomationTask | null>(
    null
  );
  const [editingTask, setEditingTask] = useState<AgentAutomationTask | null>(
    null
  );
  const [runs, setRuns] = useState<AgentAutomationRun[]>([]);
  const [runTotal, setRunTotal] = useState(0);
  const [runPage, setRunPage] = useState(1);
  const [runPageSize, setRunPageSize] = useState(DEFAULT_RUN_PAGE_SIZE);
  const [runLoading, setRunLoading] = useState(false);
  const [form] = Form.useForm();
  const loadRequestIdRef = useRef(0);
  // Inline expand state for the "View Result" panel on each task row.
  const [expandedTaskIds, setExpandedTaskIds] = useState<number[]>([]);
  const [expandLoadingTaskIds, setExpandLoadingTaskIds] = useState<number[]>(
    []
  );
  const [latestRunByTask, setLatestRunByTask] = useState<
    Record<number, AgentAutomationRun | null>
  >({});
  const [runReplyByTask, setRunReplyByTask] = useState<
    Record<number, ApiMessage | null>
  >({});

  const formatDateTime = (value?: string | null) =>
    formatDateTimeLocale(value, i18n.language);

  const formatTaskStatus = (status: string) =>
    t(`agentAutomation.status.${status}`, { defaultValue: status });

  const getTaskDisplayStatus = (task: AgentAutomationTask) => {
    if (task.is_running) return "RUNNING";
    if (task.status === "ACTIVE") return "ENABLED";
    return task.status;
  };

  const formatRunStatus = (status?: string | null) =>
    status
      ? t(`agentAutomation.runStatus.${status}`, { defaultValue: status })
      : "-";

  const formatTriggerType = (triggerType: string) =>
    t(`agentAutomation.triggerType.${triggerType}`, {
      defaultValue: triggerType,
    });

  const paginationLocale = {
    items_per_page: t("common.pagination.itemsPerPage"),
    jump_to: t("common.pagination.jumpTo"),
    page: t("common.pagination.page"),
  };

  const formatScheduleDetail = (task: AgentAutomationTask) => {
    const trigger = task.schedule_config;
    if (trigger.rule_type === "AT") {
      return formatDateTime(trigger.start_at);
    }
    if (trigger.rule_type === "INTERVAL") {
      return t("agentAutomation.page.everySeconds", {
        count: trigger.interval_seconds,
      });
    }
    return t("agentAutomation.page.cronSchedule", {
      expression: trigger.cron_expr,
    });
  };

  const resultRequests = useRef(new Map<number, { key: string }>());
  const expandedTaskIdsRef = useRef(expandedTaskIds);
  useEffect(() => {
    expandedTaskIdsRef.current = expandedTaskIds;
  }, [expandedTaskIds]);

  const loadTaskResult = useCallback(
    async (task: AgentAutomationTask, refresh = false) => {
      const taskId = task.task_id;
      const resultKey = JSON.stringify([
        task.conversation_id,
        task.last_fire_at,
        task.last_run_status,
        task.fire_count,
        task.is_running,
      ]);
      const previous = resultRequests.current.get(taskId);
      if (!refresh && previous?.key === resultKey) return;
      const request = { key: resultKey };
      resultRequests.current.set(taskId, request);
      setExpandLoadingTaskIds((current) => [
        ...current.filter((id) => id !== taskId),
        taskId,
      ]);
      let loaded = false;
      try {
        const runs = await agentAutomationService.runs(taskId, {
          page: 1,
          pageSize: 1,
        });
        if (resultRequests.current.get(taskId) !== request) return;
        const latestRun = runs.items[0] || null;
        const hasRunError =
          latestRun?.status === "FAILED" || latestRun?.status === "TIMEOUT";
        let reply = null;
        try {
          if (latestRun?.assistant_message_id != null) {
            reply = await agentAutomationService.runResult(latestRun.run_id);
          }
          loaded = true;
        } catch (error) {
          if (!hasRunError) throw error;
        }
        if (resultRequests.current.get(taskId) !== request) return;
        setLatestRunByTask((current) => ({ ...current, [taskId]: latestRun }));
        setRunReplyByTask((current) => ({
          ...current,
          [taskId]: reply,
        }));
      } catch (error: unknown) {
        if (resultRequests.current.get(taskId) !== request) return;
        message.error(
          getAutomationErrorMessage(
            error,
            t,
            "agentAutomation.page.historyLoadFailed"
          )
        );
      } finally {
        if (resultRequests.current.get(taskId) === request) {
          if (!loaded) resultRequests.current.delete(taskId);
          setExpandLoadingTaskIds((current) =>
            current.filter((id) => id !== taskId)
          );
        }
      }
    },
    [t]
  );

  const loadTasks = useCallback(async (refreshResults = false) => {
    const requestId = ++loadRequestIdRef.current;
    setLoading(true);
    try {
      const loadedTasks = await agentAutomationService.list({
        status: statusFilter,
        search: taskNameSearch,
        agentName: agentNameSearch,
        page: taskPage,
        pageSize: taskPageSize,
      });
      if (requestId === loadRequestIdRef.current) {
        setTasks(loadedTasks.items);
        setTaskTotal(loadedTasks.total);
        setTaskPage(loadedTasks.page);
        setTaskPageSize(loadedTasks.page_size);
        for (const task of loadedTasks.items) {
          if (expandedTaskIdsRef.current.includes(task.task_id)) {
            void loadTaskResult(task, refreshResults);
          }
        }
      }
    } catch (error: unknown) {
      if (requestId === loadRequestIdRef.current) {
        message.error(
          getAutomationErrorMessage(error, t, "agentAutomation.page.loadFailed")
        );
      }
    } finally {
      if (requestId === loadRequestIdRef.current) {
        setLoading(false);
      }
    }
  }, [
    agentNameSearch,
    statusFilter,
    taskNameSearch,
    taskPage,
    taskPageSize,
    loadTaskResult,
    t,
  ]);

  useEffect(() => {
    let active = true;
    const refresh = () => {
      if (active) void loadTasks();
    };
    window.addEventListener(AUTOMATION_LIST_UPDATED_EVENT, refresh);
    void Promise.resolve().then(refresh);
    return () => {
      active = false;
      window.removeEventListener(AUTOMATION_LIST_UPDATED_EVENT, refresh);
    };
  }, [loadTasks]);

  const handleTableChange: TableProps<AgentAutomationTask>["onChange"] = (
    pagination,
    filters
  ) => {
    const nextTaskName = filters.title?.[0];
    const nextAgentName = filters.agent_name?.[0];
    const nextStatus = filters.status?.[0];
    const nextTaskSearch =
      typeof nextTaskName === "string" ? nextTaskName.trim() : "";
    const nextAgentSearch =
      typeof nextAgentName === "string" ? nextAgentName.trim() : "";
    const nextStatusFilter =
      typeof nextStatus === "string"
        ? (nextStatus as AutomationTaskListStatus)
        : undefined;
    const filtersChanged =
      nextTaskSearch !== taskNameSearch ||
      nextAgentSearch !== agentNameSearch ||
      nextStatusFilter !== statusFilter;
    setTaskNameSearch(nextTaskSearch);
    setAgentNameSearch(nextAgentSearch);
    setStatusFilter(nextStatusFilter);
    setTaskPage(filtersChanged ? 1 : pagination.current || 1);
    setTaskPageSize(pagination.pageSize || DEFAULT_TASK_PAGE_SIZE);
  };

  const openEdit = (task: AgentAutomationTask) => {
    setEditingTask(task);
    form.setFieldsValue(taskToFormValues(task));
    setModalOpen(true);
  };

  const submitTask = async () => {
    if (!editingTask) return;
    const values = (await form.validateFields()) as TaskFormValues;
    try {
      await agentAutomationService.update(
        editingTask.task_id,
        buildPatchPayload(values)
      );
      message.success(t("agentAutomation.page.updateSuccess"));
      setModalOpen(false);
      setEditingTask(null);
      await loadTasks();
    } catch (error: unknown) {
      message.error(
        getAutomationErrorMessage(error, t, "agentAutomation.page.updateFailed")
      );
    }
  };

  const loadRuns = useCallback(
    async (
      task: AgentAutomationTask,
      page = runPage,
      pageSize = runPageSize
    ) => {
      setRunLoading(true);
      try {
        const loadedRuns = await agentAutomationService.runs(task.task_id, {
          page,
          pageSize,
        });
        setRuns(loadedRuns.items);
        setRunTotal(loadedRuns.total);
        setRunPage(loadedRuns.page);
        setRunPageSize(loadedRuns.page_size);
      } catch (error: unknown) {
        message.error(
          getAutomationErrorMessage(
            error,
            t,
            "agentAutomation.page.historyLoadFailed"
          )
        );
      } finally {
        setRunLoading(false);
      }
    },
    [runPage, runPageSize, t]
  );

  const openRuns = async (task: AgentAutomationTask) => {
    setSelectedTask(task);
    setHistoryOpen(true);
    setRunPage(1);
    await loadRuns(task, 1, runPageSize);
  };

  const cancelRun = async (run: AgentAutomationRun) => {
    try {
      await agentAutomationService.cancelRun(run.run_id);
      message.success(t("agentAutomation.page.cancelRunSuccess"));
      if (selectedTask) {
        await loadRuns(selectedTask);
        await loadTasks();
      }
    } catch (error: unknown) {
      message.error(
        getAutomationErrorMessage(
          error,
          t,
          "agentAutomation.page.cancelRunFailed"
        )
      );
    }
  };

  const clearTaskResult = (taskId: number) => {
    resultRequests.current.delete(taskId);
    setExpandLoadingTaskIds((current) => current.filter((id) => id !== taskId));
    setLatestRunByTask((current) => {
      const next = { ...current };
      delete next[taskId];
      return next;
    });
    setRunReplyByTask((current) => {
      const next = { ...current };
      delete next[taskId];
      return next;
    });
  };

  const confirmDeleteRun = (run: AgentAutomationRun) => {
    Modal.confirm({
      title: t("agentAutomation.page.deleteRunTitle"),
      content: t("agentAutomation.page.deleteRunDescription"),
      okText: t("agentAutomation.page.deleteRunConfirm"),
      cancelText: t("common.cancel"),
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await agentAutomationService.deleteRun(run.run_id);
          clearTaskResult(run.task_id);
          message.success(t("agentAutomation.page.deleteRunSuccess"));
          if (selectedTask) {
            await loadRuns(selectedTask);
            await loadTasks();
          }
        } catch (error: unknown) {
          message.error(
            getAutomationErrorMessage(
              error,
              t,
              "agentAutomation.page.deleteRunFailed"
            )
          );
        }
      },
    });
  };

  const runTask = async (task: AgentAutomationTask) => {
    setTasks((currentTasks) =>
      currentTasks.map((currentTask) =>
        currentTask.task_id === task.task_id
          ? { ...currentTask, is_running: true }
          : currentTask
      )
    );
    try {
      const result = await agentAutomationService.run(task.task_id);
      if (result.status === "SUCCEEDED") {
        message.success(t("agentAutomation.page.runSuccess"));
      } else if (result.status === "FAILED" || result.status === "TIMEOUT") {
        message.error(
          translateAutomationErrorCode(result.error_code, t) ??
            t(`agentAutomation.runStatus.${result.status}`)
        );
      } else {
        message.info(t(`agentAutomation.runStatus.${result.status}`));
      }
      clearTaskResult(task.task_id);
      setExpandedTaskIds((current) =>
        current.filter((id) => id !== task.task_id)
      );
    } catch (error) {
      message.error(
        getAutomationErrorMessage(error, t, "agentAutomation.page.runFailed")
      );
    } finally {
      await loadTasks();
    }
  };

  const handleToggleExpand = async (task: AgentAutomationTask) => {
    const taskId = task.task_id;
    if (expandedTaskIds.includes(taskId)) {
      setExpandedTaskIds((current) => current.filter((id) => id !== taskId));
      return;
    }
    setExpandedTaskIds((current) => [...current, taskId]);
    await loadTaskResult(task);
  };

  const pauseTask = async (task: AgentAutomationTask) => {
    try {
      await agentAutomationService.pause(task.task_id);
      message.success(t("agentAutomation.page.pauseSuccess"));
      await loadTasks();
    } catch (error) {
      message.error(
        getAutomationErrorMessage(error, t, "agentAutomation.page.pauseFailed")
      );
    }
  };

  const resumeTask = async (task: AgentAutomationTask) => {
    try {
      await agentAutomationService.resume(task.task_id);
      message.success(t("agentAutomation.page.resumeSuccess"));
      await loadTasks();
    } catch (error) {
      message.error(
        getAutomationErrorMessage(error, t, "agentAutomation.page.resumeFailed")
      );
    }
  };

  const deleteTask = async (task: AgentAutomationTask) => {
    try {
      await agentAutomationService.delete(task.task_id);
      clearTaskResult(task.task_id);
      setExpandedTaskIds((current) => current.filter((id) => id !== task.task_id));
      message.success(t("agentAutomation.page.deleteSuccess"));
      await loadTasks();
    } catch (error) {
      message.error(
        getAutomationErrorMessage(error, t, "agentAutomation.page.deleteFailed")
      );
      throw error;
    }
  };

  const confirmDeleteTask = (task: AgentAutomationTask) => {
    Modal.confirm({
      title: t("agentAutomation.page.deleteTitle"),
      content: t("agentAutomation.page.deleteDescription"),
      okText: t("agentAutomation.page.delete"),
      cancelText: t("common.cancel"),
      okButtonProps: { danger: true },
      onOk: () => deleteTask(task),
    });
  };

  const getMoreActionItems = (
    task: AgentAutomationTask
  ): MenuProps["items"] => [
    {
      key: "history",
      icon: <History size={14} aria-hidden />,
      label: t("agentAutomation.page.history"),
      onClick: () => openRuns(task),
    },
    {
      key: "edit",
      icon: <Pencil size={14} aria-hidden />,
      label: t("agentAutomation.page.edit"),
      onClick: () => openEdit(task),
    },
    { type: "divider" },
    {
      key: "delete",
      danger: true,
      icon: <Trash2 size={14} aria-hidden />,
      label: t("agentAutomation.page.delete"),
      onClick: () => confirmDeleteTask(task),
    },
  ];

  const columns: ColumnsType<AgentAutomationTask> = [
    {
      title: t("agentAutomation.page.task"),
      dataIndex: "title",
      filteredValue: taskNameSearch ? [taskNameSearch] : null,
      filterIcon: (filtered) => (
        <Search
          size={14}
          className={filtered ? "text-blue-600" : "text-gray-500"}
        />
      ),
      filterDropdown: () => (
        <CompactSearchFilter
          value={taskNameSearch}
          onChange={(value) => {
            setTaskNameSearch(value);
            setTaskPage(1);
          }}
          placeholder={t("agentAutomation.page.taskSearchPlaceholder")}
        />
      ),
      render: (_, task) => (
        <div className="min-w-0">
          <Link
            href={`/${params.locale}/newchat?conversation_id=${task.conversation_id}`}
            className="block w-fit max-w-full truncate font-medium !text-gray-900 transition-colors hover:!text-blue-600 hover:underline"
            title={t("agentAutomation.page.openConversation")}
          >
            {task.title}
          </Link>
          <div className="text-xs text-gray-500 truncate">
            {t("agentAutomation.page.conversationValue", {
              conversationId: task.conversation_id,
            })}
          </div>
        </div>
      ),
    },
    {
      title: t("agentAutomation.page.agent"),
      dataIndex: "agent_name",
      width: 190,
      filteredValue: agentNameSearch ? [agentNameSearch] : null,
      filterIcon: (filtered) => (
        <Search
          size={14}
          className={filtered ? "text-blue-600" : "text-gray-500"}
        />
      ),
      filterDropdown: () => (
        <CompactSearchFilter
          value={agentNameSearch}
          onChange={(value) => {
            setAgentNameSearch(value);
            setTaskPage(1);
          }}
          placeholder={t("agentAutomation.page.agentSearchPlaceholder")}
        />
      ),
      render: (_, task) => (
        <div className="min-w-0">
          <div className="truncate text-sm text-gray-900">
            {task.agent_name ||
              t("agentAutomation.page.agentFallback", {
                agentId: task.agent_id,
              })}
            {task.agent_deleted ? t("common.deletedAgentSuffix") : ""}
          </div>
          <div className="truncate text-xs text-gray-500">
            Agent #{task.agent_id}
          </div>
        </div>
      ),
    },
    {
      title: t("agentAutomation.page.status"),
      dataIndex: "status",
      width: 130,
      filters: taskStatusFilters.map((status) => ({
        text: formatTaskStatus(status),
        value: status,
      })),
      filteredValue: statusFilter ? [statusFilter] : null,
      filterMultiple: false,
      filterDropdown: ({ close }) => (
        <CompactStatusFilter
          currentValue={statusFilter || ""}
          onChange={(value) => {
            setStatusFilter(
              value ? (value as AutomationTaskListStatus) : undefined
            );
            setTaskPage(1);
          }}
          close={close}
          allLabel={t("agentAutomation.page.allStatuses")}
          options={taskStatusFilters.map((status) => ({
            label: formatTaskStatus(status),
            value: status,
          }))}
        />
      ),
      render: (_, task) => {
        const displayStatus = getTaskDisplayStatus(task);
        return (
          <Tag
            color={statusColor[displayStatus] || "default"}
            icon={
              displayStatus === "RUNNING" ? (
                <LoaderCircle size={12} className="animate-spin" />
              ) : undefined
            }
          >
            {formatTaskStatus(displayStatus)}
          </Tag>
        );
      },
    },
    {
      title: t("agentAutomation.page.schedule"),
      width: 180,
      render: (_, task) => (
        <div className="text-sm">
          <div>
            {task.schedule_mode === "ONCE"
              ? t("agentAutomation.page.once")
              : t("agentAutomation.page.recurring")}
          </div>
          <div className="text-xs text-gray-500">
            {formatScheduleDetail(task)}
          </div>
        </div>
      ),
    },
    {
      title: t("agentAutomation.page.lastFireAt"),
      dataIndex: "last_fire_at",
      width: 220,
      render: (value) => formatDateTime(value),
    },
    {
      title: t("agentAutomation.page.lastResult"),
      width: 220,
      render: (_, task) => {
        const isExpanded = expandedTaskIds.includes(task.task_id);
        const isLoading = expandLoadingTaskIds.includes(task.task_id);
        const canExpand = Boolean(task.last_run_status);
        return (
          <div className="text-sm">
            <div className="flex items-center gap-1">
              <span>{formatRunStatus(task.last_run_status)}</span>
              {canExpand && (
                <Tooltip
                  title={
                    isExpanded
                      ? t("agentAutomation.page.collapseResult")
                      : t("agentAutomation.page.viewResult")
                  }
                >
                  <span className="inline-flex">
                    <Button
                      type="text"
                      shape="circle"
                      size="small"
                      icon={
                        isLoading ? (
                          <LoaderCircle size={14} className="animate-spin" />
                        ) : isExpanded ? (
                          <EyeOff size={14} />
                        ) : (
                          <Eye size={14} />
                        )
                      }
                      aria-label={
                        isExpanded
                          ? t("agentAutomation.page.collapseResult")
                          : t("agentAutomation.page.viewResult")
                      }
                      onClick={(event) => {
                        event.stopPropagation();
                        void handleToggleExpand(task);
                      }}
                    />
                  </span>
                </Tooltip>
              )}
            </div>
            {task.last_error && (
              <div className="text-xs text-red-500 truncate">
                {task.last_error}
              </div>
            )}
          </div>
        );
      },
    },
    {
      title: t("agentAutomation.page.actions"),
      width: 150,
      render: (_, task) => (
        <Space size={4}>
          <Tooltip title={t("agentAutomation.page.run")}>
            <span className="inline-flex">
              <Button
                type="text"
                shape="circle"
                size="small"
                icon={
                  task.is_running ? (
                    <LoaderCircle size={14} className="animate-spin" />
                  ) : (
                    <Play size={14} />
                  )
                }
                aria-label={t("agentAutomation.page.run")}
                disabled={task.is_running}
                onClick={() => runTask(task)}
              />
            </span>
          </Tooltip>
          {task.status === "ACTIVE" ? (
            <Tooltip title={t("agentAutomation.page.pause")}>
              <Button
                type="text"
                shape="circle"
                size="small"
                icon={<Pause size={14} />}
                aria-label={t("agentAutomation.page.pause")}
                onClick={() => pauseTask(task)}
              />
            </Tooltip>
          ) : ["PAUSED", "PAUSED_BY_SYSTEM"].includes(task.status) ? (
            <Tooltip title={t("agentAutomation.page.resume")}>
              <Button
                type="text"
                shape="circle"
                size="small"
                icon={<RefreshCw size={14} />}
                aria-label={t("agentAutomation.page.resume")}
                onClick={() => resumeTask(task)}
              />
            </Tooltip>
          ) : null}
          <Tooltip title={t("agentAutomation.page.moreActions")}>
            <Dropdown
              menu={{ items: getMoreActionItems(task) }}
              trigger={["click"]}
              placement="bottomRight"
            >
              <Button
                type="text"
                shape="circle"
                size="small"
                icon={<MoreHorizontal size={14} />}
                aria-label={t("agentAutomation.page.moreActions")}
              />
            </Dropdown>
          </Tooltip>
        </Space>
      ),
    },
  ];

  return (
    <div className="w-full h-full p-8 bg-white overflow-auto">
      <div className="flex items-center justify-between mb-6">
        <div className="flex items-center gap-3">
          <CalendarClock size={24} />
          <div>
            <h1 className="text-xl font-semibold m-0">
              {t("agentAutomation.page.title")}
            </h1>
            <p className="text-sm text-gray-500 m-0">
              {t("agentAutomation.page.subtitle")}
            </p>
          </div>
        </div>
        <Space>
          <Button icon={<RefreshCw size={16} />} onClick={() => void loadTasks(true)}>
            {t("common.refresh")}
          </Button>
          <Button
            type="primary"
            icon={<MessageCirclePlus size={16} />}
            onClick={() =>
              router.push(`/${params.locale}/newchat?entry=automation`)
            }
          >
            {t("agentAutomation.page.createInChat")}
          </Button>
        </Space>
      </div>

      <Table
        rowKey="task_id"
        loading={loading}
        columns={columns}
        dataSource={tasks}
        onChange={handleTableChange}
        expandable={{
          showExpandColumn: false,
          expandedRowKeys: expandedTaskIds,
          onExpandedRowsChange: (keys) =>
            setExpandedTaskIds(keys.map((key) => Number(key))),
          rowExpandable: (task) => Boolean(task.last_run_status),
          expandedRowRender: (task) => (
            <RunResultPanel
              task={task}
              run={latestRunByTask[task.task_id]}
              reply={runReplyByTask[task.task_id]}
              loading={expandLoadingTaskIds.includes(task.task_id)}
              formatDateTime={formatDateTime}
              formatRunStatus={formatRunStatus}
              formatTriggerType={formatTriggerType}
              t={t}
              locale={params.locale}
            />
          ),
        }}
        pagination={{
          current: taskPage,
          pageSize: taskPageSize,
          total: taskTotal,
          showSizeChanger: true,
          locale: paginationLocale,
        }}
        locale={{ emptyText: t("agentAutomation.page.empty") }}
      />

      <Modal
        title={t("agentAutomation.page.editorTitle")}
        open={modalOpen}
        onCancel={() => {
          setModalOpen(false);
          setEditingTask(null);
        }}
        onOk={submitTask}
        okText={t("common.save")}
        cancelText={t("common.cancel")}
        width={720}
      >
        <Form form={form} layout="vertical">
          <Form.Item
            name="title"
            label={t("agentAutomation.page.taskName")}
            rules={[{ required: true }]}
          >
            <Input />
          </Form.Item>
          <Form.Item label={t("agentAutomation.page.agent")}>
            <Input
              value={
                editingTask
                  ? t("agentAutomation.page.agentValue", {
                      agentName:
                        editingTask.agent_name ||
                        t("agentAutomation.page.agentFallback", {
                          agentId: editingTask.agent_id,
                        }),
                      agentId: editingTask.agent_id,
                    })
                  : ""
              }
              disabled
            />
          </Form.Item>
          <Form.Item
            name="instruction"
            label={t("agentAutomation.page.instruction")}
            rules={[{ required: true }]}
          >
            <Input.TextArea rows={4} />
          </Form.Item>
          <Form.Item
            name="mode"
            label={t("agentAutomation.page.taskType")}
            rules={[{ required: true }]}
          >
            <Select
              options={[
                { label: t("agentAutomation.page.once"), value: "ONCE" },
                {
                  label: t("agentAutomation.page.recurring"),
                  value: "RECURRING",
                },
              ]}
            />
          </Form.Item>
          <Form.Item
            noStyle
            shouldUpdate={(prev, cur) =>
              prev.mode !== cur.mode || prev.rule_type !== cur.rule_type
            }
          >
            {({ getFieldValue }) => (
              <>
                <Form.Item
                  name="start_at"
                  label={t("agentAutomation.page.firstRunAt")}
                  rules={[{ required: true }]}
                >
                  <AutomationDateTimePicker language={i18n.language} />
                </Form.Item>
                {getFieldValue("mode") === "RECURRING" && (
                  <>
                    <Form.Item
                      name="rule_type"
                      label={t("agentAutomation.page.ruleType")}
                      rules={[{ required: true }]}
                    >
                      <Select
                        options={[
                          {
                            label: t("agentAutomation.page.cron"),
                            value: "CRON",
                          },
                          {
                            label: t("agentAutomation.page.interval"),
                            value: "INTERVAL",
                          },
                        ]}
                      />
                    </Form.Item>
                    {getFieldValue("rule_type") === "INTERVAL" ? (
                      <Form.Item
                        name="interval_seconds"
                        label={t("agentAutomation.page.intervalSeconds")}
                        rules={[{ required: true }]}
                      >
                        <InputNumber min={5} className="w-full" />
                      </Form.Item>
                    ) : (
                      <Form.Item
                        name="cron_expr"
                        label={t("agentAutomation.page.cronExpression")}
                        rules={[{ required: true }]}
                      >
                        <Input placeholder="0 9 * * *" />
                      </Form.Item>
                    )}
                  </>
                )}
              </>
            )}
          </Form.Item>
          <Form.Item
            name="timeout_seconds"
            label={t("agentAutomation.page.timeoutSeconds")}
          >
            <InputNumber min={60} className="w-full" />
          </Form.Item>
        </Form>
      </Modal>

      <Drawer
        title={
          selectedTask
            ? t("agentAutomation.page.historyTitleWithTask", {
                title: selectedTask.title,
              })
            : t("agentAutomation.page.historyTitle")
        }
        open={historyOpen}
        onClose={() => {
          setHistoryOpen(false);
          setSelectedTask(null);
          setRuns([]);
          setRunTotal(0);
          setRunPage(1);
        }}
        width={720}
      >
        <Table
          rowKey="run_id"
          dataSource={runs}
          loading={runLoading}
          pagination={{
            current: runPage,
            pageSize: runPageSize,
            total: runTotal,
            showSizeChanger: true,
            locale: paginationLocale,
            onChange: (page, pageSize) => {
              if (selectedTask) {
                void loadRuns(selectedTask, page, pageSize);
              }
            },
          }}
          columns={[
            {
              title: t("agentAutomation.page.status"),
              dataIndex: "status",
              width: 120,
              render: (value) => formatRunStatus(value),
            },
            {
              title: t("agentAutomation.page.trigger"),
              dataIndex: "trigger_type",
              width: 120,
              render: (value) => formatTriggerType(value),
            },
            {
              title: t("agentAutomation.page.scheduledAt"),
              dataIndex: "scheduled_fire_at",
              render: (value) => formatDateTime(value),
            },
            {
              title: t("agentAutomation.page.errorLog"),
              dataIndex: "error_message",
              render: (value, run) =>
                translateAutomationErrorCode(run.error_code, t) ??
                (value || "-"),
            },
            {
              title: t("agentAutomation.page.actions"),
              width: 130,
              render: (_, run) => {
                const isActive = ["QUEUED", "RUNNING"].includes(run.status);
                const label = t(
                  isActive
                    ? "agentAutomation.page.cancelRun"
                    : "agentAutomation.page.deleteRun"
                );
                const Icon = isActive ? Square : Trash2;
                const onAction = isActive ? cancelRun : confirmDeleteRun;
                return (
                  <Tooltip title={label}>
                    <Button
                      size="small"
                      danger={!isActive}
                      icon={<Icon size={14} />}
                      aria-label={label}
                      onClick={() => onAction(run)}
                    />
                  </Tooltip>
                );
              },
            },
          ]}
          locale={{ emptyText: t("agentAutomation.page.noRuns") }}
        />
      </Drawer>
    </div>
  );
}

interface RunResultPanelProps {
  task: AgentAutomationTask;
  run?: AgentAutomationRun | null;
  reply?: ApiMessage | null;
  loading: boolean;
  formatDateTime: (value?: string | null) => string;
  formatRunStatus: (status?: string | null) => string;
  formatTriggerType: (triggerType: string) => string;
  t: (key: string, options?: Record<string, unknown>) => string;
  locale: string;
}

function RunResultPanel({
  task,
  run,
  reply,
  loading,
  formatDateTime,
  formatRunStatus,
  formatTriggerType,
  t,
  locale,
}: RunResultPanelProps) {
  const [promptExpanded, setPromptExpanded] = useState(false);

  if (loading) {
    return (
      <div className="flex items-center gap-2 py-4 text-sm text-gray-500">
        <LoaderCircle size={14} className="animate-spin" />
        <span>{t("common.loading")}</span>
      </div>
    );
  }

  if (!run) {
    return (
      <div className="py-4 text-sm text-gray-500">
        {t("agentAutomation.page.noRuns")}
      </div>
    );
  }

  const durationSeconds =
    run.duration_ms != null ? (run.duration_ms / 1000).toFixed(2) : null;

  const hasRunError = run.status === "FAILED" || run.status === "TIMEOUT";
  const errorSummary =
    translateAutomationErrorCode(run.error_code, t) ??
    t(
      run.status === "TIMEOUT"
        ? "agentAutomation.errors.runTimeout"
        : "agentAutomation.errors.runFailed"
    );
  const errorDetails = stripAnsiControlSequences(
    run.error_message ?? ""
  ).trim();
  const output = reply?.message_id === run.assistant_message_id
    ? reply?.message
    : undefined;
  const answerParts: string[] = [];
  const logParts: string[] = [];
  if (hasRunError && errorDetails && errorDetails !== errorSummary) {
    logParts.push(errorDetails);
  }
  if (typeof output === "string") {
    (hasRunError ? logParts : answerParts).push(output);
  } else if (Array.isArray(output)) {
    for (const unit of output) {
      if (!unit.content) continue;
      const isRootAnswer =
        unit.type === "final_answer" && !unit.invocation_id && !unit.depth;
      (isRootAnswer && !hasRunError ? answerParts : logParts).push(
        unit.content
      );
    }
  }
  const finalReply = stripAnsiControlSequences(answerParts.join("")).trim();
  const runDetails = stripAnsiControlSequences(logParts.join("\n")).trim();

  return (
    <div className="px-2 py-3 space-y-3 text-sm">
      <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-gray-600">
        <span>
          <span className="text-gray-400">
            {t("agentAutomation.page.status")}:
          </span>{" "}
          <Tag color={hasRunError ? "red" : "green"} style={{ marginLeft: 0 }}>
            {formatRunStatus(run.status)}
          </Tag>
        </span>
        <span>
          <span className="text-gray-400">
            {t("agentAutomation.page.trigger")}:
          </span>{" "}
          {formatTriggerType(run.trigger_type)}
        </span>
        {run.scheduled_fire_at && (
          <span>
            <span className="text-gray-400">
              {t("agentAutomation.page.scheduledFireAt")}:
            </span>{" "}
            {formatDateTime(run.scheduled_fire_at)}
          </span>
        )}
        {run.actual_fire_at && (
          <span>
            <span className="text-gray-400">
              {t("agentAutomation.page.actualFireAt")}:
            </span>{" "}
            {formatDateTime(run.actual_fire_at)}
          </span>
        )}
        {durationSeconds && (
          <span>
            <span className="text-gray-400">
              {t("agentAutomation.page.duration")}:
            </span>{" "}
            {durationSeconds}s
          </span>
        )}
      </div>

      {run.generated_prompt && (
        <div>
          <button
            type="button"
            onClick={() => setPromptExpanded((value) => !value)}
            className="flex items-center gap-1 text-xs text-blue-600 hover:text-blue-700"
          >
            {promptExpanded ? (
              <ChevronDown size={12} />
            ) : (
              <ChevronRight size={12} />
            )}
            {promptExpanded
              ? t("agentAutomation.page.collapsePrompt")
              : t("agentAutomation.page.expandPrompt")}
          </button>
          {promptExpanded && (
            <pre className="mt-1 p-2 bg-gray-50 rounded text-xs whitespace-pre-wrap break-words max-h-48 overflow-auto">
              {run.generated_prompt}
            </pre>
          )}
        </div>
      )}

      {hasRunError ? (
        <div className="p-2 bg-red-50 rounded text-xs">
          <div className="font-medium text-red-600">
            {t("agentAutomation.page.errorMessage")}
          </div>
          <div className="text-red-600 mt-1 break-words">{errorSummary}</div>
        </div>
      ) : (
        <div>
          <div className="text-xs text-gray-400 mb-1">
            {t("agentAutomation.page.agentOutput")}
          </div>
          {finalReply ? (
            <div className="p-2 bg-gray-50 rounded whitespace-pre-wrap break-words max-h-96 overflow-auto">
              {finalReply}
            </div>
          ) : (
            <div className="text-xs text-gray-400">
              {t("agentAutomation.page.noAgentOutput")}
            </div>
          )}
        </div>
      )}

      {(runDetails || (hasRunError && run.error_code)) && (
        <details key={run.run_id}>
          <summary className="w-fit cursor-pointer text-xs text-blue-600 hover:text-blue-700">
            {t("agentAutomation.page.runDetails")}
          </summary>
          {hasRunError && run.error_code && (
            <div className="mt-2 text-xs text-gray-600">
              {t("agentAutomation.page.errorCode")}: {run.error_code}
            </div>
          )}
          {runDetails && (
            <pre className="mt-2 p-2 bg-gray-50 rounded text-xs whitespace-pre-wrap break-words max-h-96 overflow-auto">
              {runDetails}
            </pre>
          )}
        </details>
      )}

      <div>
        <Link
          href={`/${locale}/newchat?conversation_id=${task.conversation_id}`}
          className="text-xs text-blue-600 hover:text-blue-700 hover:underline"
        >
          {t("agentAutomation.page.viewFullConversation")}
        </Link>
      </div>
    </div>
  );
}
