// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";
import { isSuperAdmin } from "@/lib/roles";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Table,
  Button,
  App,
  Tooltip,
  Typography,
  Tag,
  Modal,
  Form,
  Input,
  Select,
  Spin,
} from "antd";
import {
  Trash2,
  Maximize2,
  CheckCircle,
  CircleSlash,
  Clock,
  Eye,
} from "lucide-react";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import { useTablePageSize } from "@/hooks/useTablePageSize";
import { PAGE_SIZE_OPTIONS } from "@/lib/pagination";
import { useQueryClient } from "@tanstack/react-query";

import { useAgentList } from "@/hooks/agent/useAgentList";
import { useGroupList } from "@/hooks/group/useGroupList";
import { deleteAgent, searchAgentInfo } from "@/services/agentConfigService";
import { useResourceAgentVersions } from "@/hooks/agent/useResourceAgentVersions";
import { Agent } from "@/types/agentConfig";
import ExpandEditModal from "@/components/common/ExpandEditModal";
import { getAgentDeleteErrorMessage } from "@/lib/agentDeleteError";
import { getUnavailableReasonLabels } from "@/lib/agentLabelMapper";
import ManageOfficialAgentsModal from "@/components/agent/ManageOfficialAgentsModal";

import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";

const { Text } = Typography;
const { TextArea } = Input;

interface AgentDetail extends Agent {
  prompt?: string;
  group_ids?: number[];
}

type AgentListRow = Pick<
  Agent,
  | "id"
  | "name"
  | "display_name"
  | "description"
  | "author"
  | "is_available"
  | "unavailable_reasons"
  | "group_ids"
> & {
  model_ids?: number[];
  model_names?: string[];
  is_published?: boolean;
  current_version_no?: number;
  version_label?: string | null;
};

/**
 * Floor of the table width. Columns use percentage widths, so this floor is
 * what keeps the narrowest ones (version, status) wide enough for their header
 * and content in a narrow container; below it the table scrolls horizontally
 * instead of squeezing the columns.
 */
const AGENT_TABLE_SCROLL_X = 1200;

export default function AgentList({
  tenantId,
  readOnly = false,
}: {
  tenantId: string | null;
  readOnly?: boolean;
}) {
  const { confirm } = useConfirmModal();
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const { user } = useAuthorizationContext();
  const canManageOfficialAgents = isSuperAdmin(user);
  const [form] = Form.useForm();
  const queryClient = useQueryClient();

  // View modal state
  const [editModalVisible, setEditModalVisible] = useState(false);
  const [editingAgent, setEditingAgent] = useState<AgentListRow | null>(null);
  const [isLoadingDetail, setIsLoadingDetail] = useState(false);

  // Fullscreen view modal state
  const [fullscreenEdit, setFullscreenEdit] = useState<{
    visible: boolean;
    field: "description" | "prompt" | null;
    title: string;
    value: string;
  }>({
    visible: false,
    field: null,
    title: "",
    value: "",
  });

  const { agentVersions, loadingVersions, loadVersions } =
    useResourceAgentVersions(tenantId);
  // User's manual selection for each agent (not persisted, cleared on refresh/switch)
  const [selection, setSelection] = useState({
    tenantId,
    versions: new Map<number, number>(),
  });
  if (selection.tenantId !== tenantId) {
    setSelection({ tenantId, versions: new Map() });
  }
  const selectedVersions =
    selection.tenantId === tenantId
      ? selection.versions
      : new Map<number, number>();

  const { agents, isLoading, refetch } = useAgentList(tenantId, true);
  const [keyword, setKeyword] = useState("");
  const [statusFilters, setStatusFilters] = useState<string[]>([]);
  const [groupFilters, setGroupFilters] = useState<number[]>([]);
  const [officialModalOpen, setOfficialModalOpen] = useState(false);
  // Client-side pagination of the filtered rows.
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useTablePageSize("resource-manage.agents");

  // Fetch groups for group name mapping and selection
  const { data: groupData } = useGroupList(tenantId);
  const groups = groupData?.groups || [];

  const filteredAgents = useMemo(() => {
    const normalizedKeyword = keyword.trim().toLowerCase();
    return (agents as AgentListRow[]).filter((agent) => {
      const matchesName =
        !normalizedKeyword ||
        (agent.display_name || "").toLowerCase().includes(normalizedKeyword);
      const matchesStatus =
        statusFilters.length === 0 ||
        statusFilters.includes(
          agent.is_published !== true
            ? "unpublished"
            : agent.is_available === false
              ? "unavailable"
              : "available"
        );
      const matchesGroup =
        groupFilters.length === 0 ||
        (agent.group_ids || []).some((id) => groupFilters.includes(id));
      return matchesName && matchesStatus && matchesGroup;
    });
  }, [agents, groupFilters, keyword, statusFilters]);

  // Create group name mapping
  const groupNameMap = useMemo(() => {
    const map = new Map<number, string>();
    groups.forEach((group) => {
      map.set(group.group_id, group.group_name);
    });
    return map;
  }, [groups]);

  // Get group names for agent
  const getGroupNames = (groupIds?: number[]) => {
    if (!groupIds || groupIds.length === 0) return [];
    // An agent may still carry IDs of groups deleted after the grant was
    // written. Falling back to a raw "Group 28" label would surface an
    // internal identifier as if it were a real group name, so unresolved IDs
    // are dropped instead.
    return groupIds
      .map((id) => groupNameMap.get(id))
      .filter((name): name is string => Boolean(name));
  };

  const handleDelete = async (agent: AgentListRow) => {
    try {
      // Agent ID is string in frontend type but number in backend service
      const res = await deleteAgent(Number(agent.id), tenantId ?? undefined);
      if (res.success) {
        message.success(t("businessLogic.config.error.agentDeleteSuccess"));
        queryClient.invalidateQueries({ queryKey: ["agents"] });
      } else {
        message.error(getAgentDeleteErrorMessage(res.error, t));
      }
    } catch (error) {
      message.error(t("common.unknownError"));
    }
  };

  const openEditModal = async (agent: AgentListRow) => {
    setEditingAgent(agent);
    setIsLoadingDetail(true);
    setEditModalVisible(true);

    try {
      const agentId = Number(agent.id);
      const isPublished = agent.is_published === true;

      // For published agents: user's manual selection takes priority; otherwise use current_version_no.
      // For unpublished agents, use version_no=0 (draft).
      const selectedVersionNo = isPublished
        ? (selectedVersions.get(agentId) ?? agent.current_version_no ?? 0)
        : 0;

      const res = await searchAgentInfo(
        agentId,
        tenantId ?? undefined,
        selectedVersionNo
      );
      if (res.success && res.data) {
        const detail = res.data;
        setEditingAgent(agent);
        form.setFieldsValue({
          display_name: detail.display_name,
          description: detail.description,
          prompt: detail.prompt,
          group_ids: detail.group_ids || [],
        });
      } else {
        message.error(res.message || t("common.unknownError"));
        setEditModalVisible(false);
      }
    } catch (error) {
      message.error(t("common.unknownError"));
      setEditModalVisible(false);
    } finally {
      setIsLoadingDetail(false);
    }
  };

  const handleEditModalCancel = () => {
    setEditModalVisible(false);
    setEditingAgent(null);
    form.resetFields();
  };

  // Fullscreen view handlers
  const openFullscreenEdit = (
    field: "description" | "prompt",
    title: string
  ) => {
    const value = form.getFieldValue(field) || "";
    setFullscreenEdit({
      visible: true,
      field,
      title,
      value,
    });
  };

  const handleFullscreenSave = (value: string) => {
    // In view mode, don't save changes, just close
    setFullscreenEdit({ visible: false, field: null, title: "", value: "" });
  };

  // Load agent versions when dropdown is opened
  const handleVersionDropdownOpen = async (agentId: number, open: boolean) => {
    if (!open) return;
    try {
      await loadVersions(agentId);
    } catch (error) {
      message.error(
        error instanceof Error && error.message
          ? error.message
          : t("common.unknownError")
      );
    }
  };

  const columns = [
    {
      title: t("agent.displayName"),
      dataIndex: "display_name",
      key: "display_name",
      width: "14%",
      render: (text: string) => <Text strong>{text}</Text>,
    },
    {
      title: t("agent.name"),
      dataIndex: "name",
      key: "name",
      width: "14%",
    },
    {
      title: t("agent.llmModel"),
      key: "llm_model",
      width: "18%",
      render: (_: unknown, record: AgentListRow) => {
        const modelNames = Array.isArray(record.model_names)
          ? record.model_names
          : [];
        const primary = modelNames[0] || "-";
        const secondary =
          modelNames.length > 1 ? modelNames.slice(1).join(", ") : "";
        return (
          <div>
            <div className="font-medium">{primary}</div>
            {secondary ? (
              <div className="text-sm text-gray-500">{secondary}</div>
            ) : null}
          </div>
        );
      },
    },
    {
      title: t("agent.userGroup"),
      dataIndex: "group_ids",
      key: "group_names",
      width: "16%",
      render: (groupIds: number[]) => {
        const names = getGroupNames(groupIds);
        return (
          <div className="flex flex-wrap gap-1">
            {names.length > 0 ? (
              names.map((name, index) => (
                <Tag key={index} color="blue" variant="outlined">
                  {name}
                </Tag>
              ))
            ) : (
              <span className="text-gray-400">
                {t("agent.userGroup.empty")}
              </span>
            )}
          </div>
        );
      },
    },
    {
      title: t("agent.version"),
      key: "version",
      width: "14%",
      render: (_: unknown, record: AgentListRow) => {
        const agentId = Number(record.id);
        const isPublished = record.is_published === true;

        // If not published, show "无已发布版本"
        if (!isPublished) {
          return (
            <span className="text-gray-400">
              {t("agent.version.noPublished")}
            </span>
          );
        }

        const versions = agentVersions.get(agentId) || [];
        const isLoading = loadingVersions.get(agentId) || false;
        const currentVersionNo = record.current_version_no || 0;

        // User's manual selection takes priority; otherwise show current_version_no (the bound version).
        // Fall back to highest version only if current_version_no is 0 and versions have loaded.
        const hasUserSelected = selectedVersions.has(agentId);
        const selectedVersionNo = hasUserSelected
          ? selectedVersions.get(agentId)!
          : currentVersionNo > 0
            ? currentVersionNo
            : versions.length > 0
              ? versions[0].version_no
              : undefined;

        // Build options: only published versions (no draft version 0)
        const options = versions.map((version) => ({
          label: version.version_name,
          value: version.version_no,
        }));

        if (!agentVersions.has(agentId) && currentVersionNo > 0) {
          options.push({
            label: record.version_label ?? String(currentVersionNo),
            value: currentVersionNo,
          });
        }

        const selectedLabel = options.find(
          (option) => option.value === selectedVersionNo
        )?.label;

        return (
          <Tooltip title={selectedLabel}>
            <Select
              placeholder={t("agent.version.select")}
              value={selectedVersionNo}
              loading={isLoading}
              onDropdownVisibleChange={(open) =>
                handleVersionDropdownOpen(agentId, open)
              }
              onChange={(value) => {
                setSelection((previous) => ({
                  tenantId,
                  versions: new Map(
                    previous.tenantId === tenantId ? previous.versions : []
                  ).set(agentId, value),
                }));
              }}
              style={{ width: "100%" }}
              options={options}
            />
          </Tooltip>
        );
      },
    },
    {
      title: t("common.status"),
      key: "status",
      width: "10%",
      render: (_: unknown, record: AgentListRow) => {
        const isPublished = record.is_published === true;

        // If not published, only show unpublished status
        if (!isPublished) {
          return (
            <div className="flex items-center gap-2 min-w-0">
              <Tag
                color="#AEB6BF"
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  whiteSpace: "nowrap",
                  flexShrink: 0,
                }}
                variant="solid"
              >
                <span className="inline-flex items-center mr-1">
                  <Clock className="w-3 h-3" />
                </span>
                {t("agent.status.unpublished")}
              </Tag>
            </div>
          );
        }

        // If published, show available/unavailable status
        const isAvailable = record.is_available !== false;
        const reasons = Array.isArray(record.unavailable_reasons)
          ? record.unavailable_reasons.filter((r) => Boolean(r))
          : [];
        const reasonLabels = getUnavailableReasonLabels(reasons, t);

        return (
          <div className="flex items-center gap-2 min-w-0">
            {isAvailable ? (
              <Tag
                color="#229954"
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  whiteSpace: "nowrap",
                  flexShrink: 0,
                }}
                variant="solid"
              >
                <span className="inline-flex items-center mr-1">
                  <CheckCircle className="w-3 h-3" />
                </span>
                {t("mcpConfig.status.available")}
              </Tag>
            ) : (
              <Tooltip
                title={reasonLabels.length > 0 ? reasonLabels.join(", ") : "-"}
                placement="top"
              >
                <Tag
                  color="#E74C3C"
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    whiteSpace: "nowrap",
                    flexShrink: 0,
                  }}
                  variant="solid"
                >
                  <span className="inline-flex items-center mr-1">
                    <CircleSlash className="w-3.5 h-3" />
                  </span>
                  {t("mcpConfig.status.unavailable")}
                </Tag>
              </Tooltip>
            )}
          </div>
        );
      },
    },
    {
      title: t("common.actions"),
      key: "action",
      width: "14%",
      render: (_: any, record: AgentListRow) => (
        <div className="flex items-center space-x-2">
          <Tooltip title={t("agent.action.view")}>
            <Button
              type="text"
              icon={<Eye className="h-4 w-4" />}
              onClick={() => openEditModal(record)}
              size="small"
            />
          </Tooltip>
          {!readOnly && (
            <Tooltip title={t("common.delete")}>
              <Button
                type="text"
                danger
                icon={<Trash2 className="h-4 w-4" />}
                size="small"
                onClick={() =>
                  confirm({
                    title: t("businessLogic.config.modal.deleteTitle"),
                    content: t("businessLogic.config.modal.deleteContent", {
                      name: record.display_name,
                    }),
                    okText: t("common.confirm"),
                    cancelText: t("common.cancel"),
                    onOk: () => handleDelete(record),
                  })
                }
              />
            </Tooltip>
          )}
        </div>
      ),
    },
  ];

  return (
    <div className="flex flex-col h-full overflow-hidden">
      <div className="mb-3 flex items-center gap-2">
        <Input.Search
          allowClear
          value={keyword}
          onChange={(event) => setKeyword(event.target.value)}
          placeholder={t("tenantResources.agents.searchPlaceholder")}
          className="w-56"
        />
        <Select
          mode="multiple"
          allowClear
          value={statusFilters}
          onChange={setStatusFilters}
          options={[
            {
              label: t("agent.status.unpublished"),
              value: "unpublished",
            },
            {
              label: t("tenantResources.agents.available"),
              value: "available",
            },
            {
              label: t("tenantResources.agents.unavailable"),
              value: "unavailable",
            },
          ]}
          placeholder={t("tenantResources.agents.filterStatus")}
          className="w-36"
        />
        <Select
          mode="multiple"
          allowClear
          showSearch
          optionFilterProp="label"
          value={groupFilters}
          onChange={setGroupFilters}
          options={groups.map((group) => ({
            label: group.group_name,
            value: group.group_id,
          }))}
          placeholder={t("tenantResources.agents.filterGroup")}
          className="w-48"
        />
        {canManageOfficialAgents && (
          <Button
            className="ml-auto"
            onClick={() => setOfficialModalOpen(true)}
          >
            {t("ui.localization.manageOfficialAgents")}
          </Button>
        )}
      </div>
      <div className="flex-1 overflow-hidden">
        <Table
          columns={columns}
          dataSource={filteredAgents}
          rowKey="id"
          loading={isLoading}
          size="small"
          pagination={{
            current: page,
            pageSize,
            showSizeChanger: true,
            pageSizeOptions: PAGE_SIZE_OPTIONS,
            onChange: (nextPage, nextPageSize) => {
              // A new page size restarts from page 1.
              if (nextPageSize !== pageSize) {
                setPageSize(nextPageSize);
                setPage(1);
              } else {
                setPage(nextPage);
              }
            },
          }}
          locale={{ emptyText: t("space.noAgents") }}
          scroll={{ x: AGENT_TABLE_SCROLL_X, y: "calc(100vh - 480px)" }}
          className="[&_.ant-table]:h-full"
        />
      </div>

      {/* View Modal */}
      <Modal
        title={t("agent.action.view")}
        open={editModalVisible}
        onCancel={handleEditModalCancel}
        footer={[
          <Button key="close" onClick={handleEditModalCancel}>
            {t("common.cancel")}
          </Button>,
        ]}
        width={700}
      >
        <Spin spinning={isLoadingDetail}>
          <Form form={form} layout="vertical">
            <Form.Item name="display_name" label={t("agent.displayName")}>
              <Input placeholder={t("agent.displayName")} readOnly />
            </Form.Item>

            <Form.Item noStyle shouldUpdate>
              {() => (
                <Form.Item name="description" label={t("agent.description")}>
                  <div style={{ position: "relative" }}>
                    <TextArea
                      value={form.getFieldValue("description")}
                      placeholder={t("agent.description")}
                      autoSize={{ minRows: 4, maxRows: 6 }}
                      style={{ resize: "none", paddingRight: 32 }}
                      readOnly
                    />
                    <Tooltip title={t("common.fullscreen")}>
                      <Button
                        type="text"
                        icon={<Maximize2 className="h-4 w-4" />}
                        onClick={() =>
                          openFullscreenEdit(
                            "description",
                            t("agent.description")
                          )
                        }
                        style={{
                          position: "absolute",
                          right: 4,
                          top: 4,
                          padding: 4,
                        }}
                      />
                    </Tooltip>
                  </div>
                </Form.Item>
              )}
            </Form.Item>

            <Form.Item noStyle shouldUpdate>
              {() => (
                <Form.Item
                  name="prompt"
                  label={t("systemPrompt.card.prompt.title")}
                >
                  <div style={{ position: "relative" }}>
                    <TextArea
                      value={form.getFieldValue("prompt")}
                      placeholder={t("systemPrompt.card.prompt.title")}
                      autoSize={{ minRows: 5, maxRows: 8 }}
                      style={{ resize: "none", paddingRight: 32 }}
                      readOnly
                    />
                    <Tooltip title={t("common.fullscreen")}>
                      <Button
                        type="text"
                        icon={<Maximize2 className="h-4 w-4" />}
                        onClick={() =>
                          openFullscreenEdit(
                            "prompt",
                            t("systemPrompt.card.prompt.title")
                          )
                        }
                        style={{
                          position: "absolute",
                          right: 4,
                          top: 4,
                          padding: 4,
                        }}
                      />
                    </Tooltip>
                  </div>
                </Form.Item>
              )}
            </Form.Item>

            <Form.Item name="group_ids" label={t("agent.userGroup")}>
              <Select
                mode="multiple"
                placeholder={t("agent.userGroup")}
                options={groups.map((group) => ({
                  label: group.group_name,
                  value: group.group_id,
                }))}
                open={false}
                onDropdownVisibleChange={() => false}
                onClick={(e) => e.preventDefault()}
                onFocus={(e) => e.target.blur()}
                tagRender={(props) => {
                  const { label } = props;
                  return (
                    <Tag
                      style={{
                        margin: "2px",
                        border: "1px solid #d9d9d9",
                      }}
                    >
                      {label}
                    </Tag>
                  );
                }}
              />
            </Form.Item>
          </Form>
        </Spin>
      </Modal>
      <ManageOfficialAgentsModal
        open={officialModalOpen}
        onClose={() => setOfficialModalOpen(false)}
      />

      {/* Fullscreen View Modal */}
      <ExpandEditModal
        open={fullscreenEdit.visible}
        title={fullscreenEdit.title}
        content={fullscreenEdit.value}
        onClose={() =>
          setFullscreenEdit({
            visible: false,
            field: null,
            title: "",
            value: "",
          })
        }
        onSave={handleFullscreenSave}
        readOnly={true}
      />
    </div>
  );
}
