// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";

import { getRoleColor } from "@/lib/auth";
import log from "@/lib/logger";
import { roleLabelKey } from "@/lib/roles";
import { isSessionExpired } from "@/const/errorCode";
import { ApiError } from "@/services/api";
import { getRoleOptions, type RoleSummary } from "@/services/roleService";

import React, { useMemo, useState, useEffect } from "react";
import { useTranslation } from "react-i18next";
import dayjs from "dayjs";
import {
  Table,
  Button,
  Modal,
  Form,
  Input,
  Select,
  message,
  Tag,
  Collapse,
  DatePicker,
  Progress,
  Tooltip,
} from "antd";
import { copyToClipboard } from "@/lib/clipboard";
import { ColumnsType } from "antd/es/table";
import { useInvitationList } from "@/hooks/invitation/useInvitationList";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { useGroupTree } from "@/hooks/group/useGroupTree";
import { buildDisplayNameMap } from "@/hooks/group/groupDisplay";
import GroupTreeSelect from "@/components/group/GroupTreeSelect";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import { useTablePageSize } from "@/hooks/useTablePageSize";
import { PAGE_SIZE_OPTIONS, PAGE_SIZE_SELECT_PROPS } from "@/lib/pagination";
import { getTenantDefaultGroupId } from "@/services/groupService";
import {
  createInvitation,
  updateInvitation,
  deleteInvitation,
  checkInvitationCodeExists,
  type Invitation,
  type CreateInvitationRequest,
  type UpdateInvitationRequest,
} from "@/services/invitationService";
import {
  Plus,
  Edit,
  Trash2,
  CheckCircle,
  Clock,
  XCircle,
  Copy,
  CircleSlash,
} from "lucide-react";
import { formatDate } from "@/lib/date";
import {
  ASSET_OWNER_INVITE_CODE_TYPE,
  ASSET_OWNER_TENANT_ID,
} from "@/const/auth";

const { Panel } = Collapse;

/** Stable stand-in for a list that has not been fetched, so memoized dependents do not recompute. */
const EMPTY_INVITATIONS: Invitation[] = [];

export default function InvitationList({
  tenantId,
  readOnly = false,
  refreshKey,
}: {
  tenantId: string | null;
  readOnly?: boolean;
  refreshKey?: number;
}) {
  const { confirm } = useConfirmModal();
  const { t } = useTranslation("common");
  const { hasPermission } = useAuthorizationContext();
  const canCreateInvitation =
    !readOnly && hasPermission("tenant.invite:create");
  const canEditInvitation = !readOnly && hasPermission("tenant.invite:edit");
  const canDeleteInvitation =
    !readOnly && hasPermission("tenant.invite:delete");
  const isAssetOwnerInviteContext = tenantId === ASSET_OWNER_TENANT_ID;
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useTablePageSize(
    "resource-manage.invitations"
  );
  // Multi-tenant collapse view: one page per tenant panel, one shared size.
  const [tenantPages, setTenantPages] = useState<Record<string, number>>({});
  const [multiPageSize, setMultiPageSize] = useTablePageSize(
    "resource-manage.invitations-multi"
  );
  const [editingInvitation, setEditingInvitation] = useState<Invitation | null>(
    null
  );
  const [modalVisible, setModalVisible] = useState(false);
  const [roleOptionList, setRoleOptionList] = useState<RoleSummary[]>([]);

  const [form] = Form.useForm();

  useEffect(() => {
    if (!tenantId) {
      setRoleOptionList([]);
      return;
    }
    let cancelled = false;
    getRoleOptions(tenantId)
      .then((options) => {
        if (!cancelled) setRoleOptionList(options);
      })
      .catch(() => {
        if (!cancelled) setRoleOptionList([]);
      });
    return () => {
      cancelled = true;
    };
  }, [tenantId, refreshKey]);

  const roleNames = useMemo(
    () => new Map(roleOptionList.map((role) => [role.role_id, role.role_name])),
    [roleOptionList]
  );
  const roleLabel = (role: string) => {
    const key = roleLabelKey(role);
    if (key) return t(key);
    return (
      roleNames.get(role) ??
      (/^R\d+$/.test(role) ? t("tenantResources.roles.retired") : role)
    );
  };

  // Fetch invitations
  const { data, isLoading, refetch } = useInvitationList({
    tenant_id: tenantId === null ? undefined : tenantId,
    page: currentPage,
    page_size: pageSize,
    sort_by: "update_time",
    sort_order: "desc",
  });

  // Trigger refetch when refreshKey changes
  useEffect(() => {
    if (refreshKey && refreshKey > 0 && tenantId !== null) {
      refetch();
    }
  }, [refreshKey, tenantId, refetch]);

  // Fetch the group tree for selection and disambiguated display names.
  const {
    flat: groups,
    isSuccess: groupsLoaded,
    isError: groupsLoadFailed,
  } = useGroupTree(isAssetOwnerInviteContext ? null : tenantId);

  const invitations = data?.items ?? EMPTY_INVITATIONS;

  const openCreate = async () => {
    setEditingInvitation(null);
    form.resetFields();

    let defaultGroupIds: number[] = [];
    if (isAssetOwnerInviteContext) {
      form.setFieldsValue({
        code_type: ASSET_OWNER_INVITE_CODE_TYPE,
        capacity: 1,
        group_ids: [],
      });
    } else {
      if (tenantId) {
        try {
          const defaultGroupId = await getTenantDefaultGroupId(tenantId);
          if (defaultGroupId) {
            defaultGroupIds = [defaultGroupId];
          }
        } catch (error) {
          log.warn("Failed to get default group:", error);
          message.warning(
            t("tenantResources.invitation.loadDefaultGroupFailed")
          );
        }
      }
      form.setFieldsValue({
        roles: ["USER"],
        capacity: 1,
        group_ids: defaultGroupIds,
      });
    }
    setModalVisible(true);
  };

  const openEdit = (invitation: Invitation) => {
    setEditingInvitation(invitation);
    form.setFieldsValue({
      roles: invitation.roles ?? [
        {
          ADMIN_INVITE: "ADMIN",
          DEV_INVITE: "DEV",
          USER_INVITE: "USER",
          ASSET_OWNER_INVITE: "ASSET_OWNER",
        }[invitation.code_type] ?? "USER",
      ],
      capacity: invitation.capacity,
      invitation_code: invitation.invitation_code,
      group_ids: toLiveGroupIds(invitation.group_ids),
      expiry_date: invitation.expiry_date
        ? dayjs(invitation.expiry_date)
        : undefined,
    });
    setModalVisible(true);
  };

  const showInvitationError = (error: unknown, fallbackKey: string) => {
    const code = error instanceof ApiError ? String(error.code) : "";
    if (code === "401" || code === "499" || isSessionExpired(code)) return;
    message.error(t(code === "403" ? "errorCode.000201" : fallbackKey));
  };

  const handleDelete = async (invitationCode: string) => {
    try {
      await deleteInvitation(invitationCode);
      message.success(t("tenantResources.invitation.invitationDeleted"));
      refetch();
    } catch (error) {
      showInvitationError(error, "tenantResources.invitation.deleteFailed");
    }
  };

  const handleSubmit = async () => {
    try {
      const values = await form.validateFields();

      if (tenantId === null) {
        message.error(t("common.noTenantSelected"));
        return;
      }

      // Format expiry_date from dayjs to string
      const formattedExpiryDate =
        values.expiry_date && dayjs(values.expiry_date).isValid()
          ? dayjs(values.expiry_date).format("YYYY-MM-DD")
          : undefined;

      if (editingInvitation) {
        const previousExpiryDate = editingInvitation.expiry_date
          ? dayjs(editingInvitation.expiry_date).format("YYYY-MM-DD")
          : undefined;
        const updateData: UpdateInvitationRequest = {
          capacity: values.capacity,
          group_ids: toLiveGroupIds(values.group_ids),
        };
        if (formattedExpiryDate !== previousExpiryDate) {
          updateData.expiry_date = formattedExpiryDate ?? null;
        }
        await updateInvitation(editingInvitation.invitation_code, updateData);
        message.success(t("tenantResources.invitation.invitationUpdated"));
      } else {
        // Asset-owner page hides code_type in the form; always send ASSET_OWNER_INVITE on create.
        const codeType = isAssetOwnerInviteContext
          ? ASSET_OWNER_INVITE_CODE_TYPE
          : undefined;
        const createData: CreateInvitationRequest = {
          tenant_id: isAssetOwnerInviteContext
            ? ASSET_OWNER_TENANT_ID
            : tenantId!,
          code_type: codeType,
          roles: isAssetOwnerInviteContext ? undefined : values.roles,
          invitation_code: values.invitation_code?.toUpperCase(),
          capacity: values.capacity,
          group_ids: isAssetOwnerInviteContext ? [] : values.group_ids || [],
          expiry_date: formattedExpiryDate,
        };
        await createInvitation(createData);
        message.success(t("tenantResources.invitation.invitationCreated"));
      }
      setModalVisible(false);
      refetch();
    } catch (error: unknown) {
      // Ant Design rejects with { errorFields } when a form rule fails; the
      // field messages are already shown next to the inputs.
      if (
        typeof error === "object" &&
        error !== null &&
        "errorFields" in error
      ) {
        return;
      }
      const errorCode =
        typeof error === "object" && error !== null && "code" in error
          ? Number((error as { code: unknown }).code)
          : NaN;
      const failureKey = editingInvitation
        ? "tenantResources.invitation.updateFailed"
        : errorCode === 409
          ? "tenantResources.invitation.alreadyExists"
          : "tenantResources.invitation.createFailed";
      showInvitationError(error, failureKey);
    }
  };

  // Disambiguated display names: duplicate names carry their ancestor path.
  const groupDisplayNameMap = useMemo(
    () => buildDisplayNameMap(groups),
    [groups]
  );

  // IDs of groups that still exist. An invitation issued before a group was
  // deleted keeps that ID in its row, and the backend rejects the whole update
  // with 403 when the submitted list names a group it cannot resolve. Both the
  // form seed and the submitted payload are reduced to live IDs so editing an
  // unrelated field (capacity, expiry) on such an invitation still succeeds.
  const liveGroupIds = useMemo(
    () => new Set(groups.map((group) => group.group_id)),
    [groups]
  );
  // `groups` is also empty while the tree is still loading or when the request
  // failed, and in those states it says nothing about which groups are alive.
  // Prune only after the tree was fetched: filtering on an unloaded tree would
  // strip every group from the invitation without the user asking for it.
  const toLiveGroupIds = (groupIds?: number[] | null) =>
    groupsLoaded
      ? (groupIds ?? []).filter((id) => liveGroupIds.has(id))
      : (groupIds ?? []);

  // Get group display names for invitation
  const getGroupNames = (groupIds?: number[]) => {
    if (!groupIds || groupIds.length === 0) return [];
    // An invitation may still carry IDs of groups deleted after it was issued.
    // Falling back to a raw "Group 28" label would surface an internal
    // identifier as if it were a real group name, so unresolved IDs are
    // dropped instead.
    return groupIds
      .map((id) => groupDisplayNameMap.get(id))
      .filter((name): name is string => Boolean(name));
  };

  const columns: ColumnsType<Invitation> = useMemo(
    () => [
      {
        title: t("tenantResources.invitation.invitationCode"),
        dataIndex: "invitation_code",
        key: "invitation_code",
        width: 80,
        render: (code: string) =>
          !canEditInvitation ? (
            "—"
          ) : (
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono font-medium">{code}</span>
              <Tooltip title={t("common.copy")}>
                <Button
                  type="text"
                  icon={<Copy className="h-4 w-4" />}
                  onClick={async () => {
                    await copyToClipboard(code);
                    message.success(t("common.copied"));
                  }}
                  aria-label={t("common.copy")}
                />
              </Tooltip>
            </div>
          ),
      },
      {
        title: t("tenantResources.invitation.codeType"),
        dataIndex: "code_type",
        key: "code_type",
        width: 80,
        render: (type: string, record: Invitation) => (
          <>
            {(
              record.roles ?? [
                {
                  ADMIN_INVITE: "ADMIN",
                  DEV_INVITE: "DEV",
                  USER_INVITE: "USER",
                  ASSET_OWNER_INVITE: "ASSET_OWNER",
                }[type] ?? type,
              ]
            ).map((role) => (
              <Tag
                key={role}
                color={roleLabelKey(role) ? getRoleColor(role) : "blue"}
              >
                {record.role_names?.[role] ?? roleLabel(role)}
              </Tag>
            ))}
          </>
        ),
      },
      {
        title: t("tenantResources.invitation.usage"),
        key: "usage",
        width: 80,
        render: (_, record: Invitation) => {
          const { capacity, used_times } = record;
          const remaining = capacity - used_times;
          const percent = Math.round((remaining / capacity) * 100);
          return (
            <div className="flex ml-5">
              <Progress
                type="dashboard"
                percent={percent}
                gapDegree={100}
                format={() =>
                  t("tenantResources.invitation.remaining", { remaining })
                }
                size={20}
                strokeColor={remaining > 0 ? "#52c41a" : "#ff4d4f"}
              />
            </div>
          );
        },
      },
      {
        title: t("tenantResources.invitation.expiryDate"),
        dataIndex: "expiry_date",
        key: "expiry_date",
        width: 120,
        render: (date: string) =>
          date ? (
            formatDate(date)
          ) : (
            <span className="text-gray-400">
              {t("tenantResources.invitation.noExpiry")}
            </span>
          ),
      },
      {
        title: t("tenantResources.invitation.groupNames"),
        dataIndex: "group_ids",
        key: "group_names",
        width: 300,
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
                  {t("tenantResources.invitation.noGroups")}
                </span>
              )}
            </div>
          );
        },
      },
      {
        title: t("tenantResources.invitation.status"),
        dataIndex: "status",
        key: "status",
        width: 120,
        render: (status: string) => {
          const color =
            status === "IN_USE"
              ? "#229954"
              : status === "EXPIRE"
                ? "#AEB6BF"
                : status === "RUN_OUT"
                  ? "#E74C3C"
                  : "#2E4053";

          const icon =
            status === "IN_USE" ? (
              <CheckCircle className="w-3 h-3" />
            ) : status === "EXPIRE" ? (
              <Clock className="w-3 h-3" />
            ) : status === "RUN_OUT" ? (
              <CircleSlash className="w-3.5 h-3" />
            ) : (
              <XCircle className="w-3 h-3" />
            );

          return (
            <Tag
              color={color}
              style={{
                display: "inline-flex",
                alignItems: "center",
                whiteSpace: "nowrap",
                flexShrink: 0,
              }}
              variant="solid"
            >
              <span className="inline-flex items-center mr-1">{icon}</span>
              {t(`tenantResources.invitation.status.${status}`, {
                defaultValue: t("common.unknown"),
              })}
            </Tag>
          );
        },
      },
      {
        title: t("tenantResources.invitation.actions"),
        key: "actions",
        width: 200,
        fixed: "right",
        render: (_, record: Invitation) => (
          <div className="flex items-center space-x-2">
            {canEditInvitation && (
              <Tooltip title={t("tenantResources.invitation.editInvitation")}>
                <Button
                  type="text"
                  icon={<Edit className="h-4 w-4" />}
                  aria-label={t("common.edit")}
                  onClick={() => openEdit(record)}
                  size="small"
                />
              </Tooltip>
            )}
            {canDeleteInvitation && (
              <Tooltip title={t("tenantResources.invitation.deleteInvitation")}>
                <Button
                  type="text"
                  danger
                  icon={<Trash2 className="h-4 w-4" />}
                  size="small"
                  onClick={() =>
                    confirm({
                      title: t(
                        "tenantResources.invitation.confirmDeleteInvitation",
                        { code: record.invitation_code }
                      ),
                      content: t("common.cannotBeUndone"),
                      okText: t("common.confirm"),
                      cancelText: t("common.cancel"),
                      onOk: () => handleDelete(record.invitation_code),
                    })
                  }
                />
              </Tooltip>
            )}
          </div>
        ),
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [groupDisplayNameMap, canEditInvitation, canDeleteInvitation, roleOptionList, t]
  );
  const visibleColumns =
    !canEditInvitation && !canDeleteInvitation
      ? columns.filter((column) => column.key !== "actions")
      : columns;

  // Group invitations by tenant for collapse view
  const groupedInvitations = useMemo(() => {
    if (tenantId) return null; // Don't group when tenant is selected

    const groups: Record<string, Invitation[]> = {};
    invitations.forEach((invitation) => {
      const tenantId = invitation.tenant_id || "unknown";
      if (!groups[tenantId]) {
        groups[tenantId] = [];
      }
      groups[tenantId].push(invitation);
    });
    return groups;
  }, [invitations, tenantId]);

  return (
    <div className="flex flex-col h-full overflow-hidden">
      <div className="mb-4 flex justify-between items-center flex-shrink-0">
        <div />
        <div>
          {canCreateInvitation && (
            <Button
              type="primary"
              onClick={openCreate}
              icon={<Plus className="h-4 w-4" />}
            >
              {t("tenantResources.invitation.createInvitation")}
            </Button>
          )}
        </div>
      </div>

      {tenantId ? (
        // Single tenant view with pagination
        <Table
          columns={visibleColumns}
          dataSource={invitations}
          loading={isLoading}
          rowKey="invitation_id"
          pagination={{
            current: currentPage,
            pageSize: pageSize,
            total: data?.total ?? 0,
            showSizeChanger: PAGE_SIZE_SELECT_PROPS,
            pageSizeOptions: PAGE_SIZE_OPTIONS,
            showTotal: (total) => t("common.pagination.total", { total }),
            onChange: (page, size) => {
              // A new page size restarts from page 1.
              if (size !== pageSize) {
                setPageSize(size);
                setCurrentPage(1);
              } else {
                setCurrentPage(page);
              }
            },
          }}
          scroll={{ y: "calc(100vh - 560px)" }}
          className="flex-1 [&_.ant-table]:h-full"
        />
      ) : (
        // Multi-tenant view with collapse
        <Collapse>
          {Object.entries(groupedInvitations || {}).map(
            ([tenantId, tenantInvitations]) => (
              <Panel
                header={
                  tenantId === ASSET_OWNER_TENANT_ID
                    ? t("tenantResources.invitation.assetOwnerTab")
                    : t("tenantResources.invitation.tenantHeading", {
                        tenant:
                          tenantId === "unknown"
                            ? t("common.unknown")
                            : tenantId,
                      })
                }
                key={tenantId}
              >
                <Table
                  columns={visibleColumns}
                  dataSource={tenantInvitations}
                  loading={isLoading}
                  rowKey="invitation_id"
                  pagination={{
                    current: tenantPages[tenantId] ?? 1,
                    pageSize: multiPageSize,
                    showSizeChanger: PAGE_SIZE_SELECT_PROPS,
                    pageSizeOptions: PAGE_SIZE_OPTIONS,
                    onChange: (nextPage, nextPageSize) => {
                      // A new page size restarts every panel from page 1.
                      if (nextPageSize !== multiPageSize) {
                        setMultiPageSize(nextPageSize);
                        setTenantPages({});
                      } else {
                        setTenantPages((prev) => ({
                          ...prev,
                          [tenantId]: nextPage,
                        }));
                      }
                    },
                  }}
                  size="small"
                  scroll={{ x: 1000 }}
                />
              </Panel>
            )
          )}
        </Collapse>
      )}

      {/* Create/Edit Modal */}
      <Modal
        title={
          <span>
            {editingInvitation
              ? `${t("tenantResources.invitation.editInvitation")}: ${editingInvitation.invitation_code}`
              : t("tenantResources.invitation.createInvitation")}
          </span>
        }
        open={modalVisible}
        onOk={handleSubmit}
        onCancel={() => setModalVisible(false)}
        okText={t("common.confirm")}
        cancelText={t("common.cancel")}
        width={600}
      >
        <Form form={form} layout="vertical">
          {!editingInvitation && !isAssetOwnerInviteContext && (
            <Form.Item
              name="roles"
              label={t("tenantResources.invitation.codeType")}
              rules={[
                {
                  required: true,
                  type: "array",
                  message: t("tenantResources.invitation.codeTypeRequired"),
                },
              ]}
            >
              <Select
                mode="multiple"
                showSearch={{ optionFilterProp: "label" }}
                options={roleOptionList.map((item) => ({
                  value: item.role_id,
                  label: roleLabel(item.role_id),
                }))}
              />
            </Form.Item>
          )}

          {!editingInvitation && (
            <Form.Item
              name="invitation_code"
              label={t("tenantResources.invitation.invitationCode")}
              rules={[
                {
                  pattern: /^[A-Z0-9]*$/,
                  message: t(
                    "tenantResources.invitation.invitationCodeInvalid"
                  ),
                },
                {
                  validator: async (_, value) => {
                    if (!value) {
                      return;
                    }
                    let exists: boolean;
                    try {
                      exists = await checkInvitationCodeExists(value);
                    } catch {
                      throw new Error(
                        t("tenantResources.invitation.checkFailed")
                      );
                    }
                    if (exists) {
                      throw new Error(
                        t("tenantResources.invitation.alreadyExists")
                      );
                    }
                  },
                },
              ]}
            >
              <Input
                placeholder={t(
                  "tenantResources.invitation.invitationCodePlaceholder"
                )}
                onChange={(e) => {
                  const value = e.target.value
                    .toUpperCase()
                    .replace(/[^A-Z0-9]/g, "");
                  form.setFieldsValue({ invitation_code: value });
                }}
              />
            </Form.Item>
          )}

          <Form.Item
            name="capacity"
            label={t("tenantResources.invitation.capacity")}
            rules={[
              {
                required: true,
                message: t("tenantResources.invitation.capacityRequired"),
              },
              {
                validator: async (_, value) => {
                  if (!value) return;
                  const numValue = Number(value);
                  if (isNaN(numValue) || numValue < 1) {
                    throw new Error(
                      t("tenantResources.invitation.capacityMin")
                    );
                  }
                },
              },
            ]}
          >
            <Input
              type="number"
              placeholder={t("tenantResources.invitation.capacity")}
              min={1}
            />
          </Form.Item>

          {!isAssetOwnerInviteContext && (
            <Form.Item
              name="group_ids"
              label={t("tenantResources.invitation.groupNames")}
              validateStatus={groupsLoadFailed ? "warning" : undefined}
              help={
                groupsLoadFailed
                  ? t("tenantResources.invitation.loadGroupsFailed")
                  : undefined
              }
            >
              <GroupTreeSelect
                multiple
                groups={groups}
                placeholder={t("tenantResources.invitation.groupNames")}
              />
            </Form.Item>
          )}

          <Form.Item
            name="expiry_date"
            label={t("tenantResources.invitation.expiryDate")}
            extra={
              editingInvitation &&
              t("tenantResources.invitation.clearExpiryHint")
            }
          >
            <DatePicker
              allowClear
              format="YYYY-MM-DD"
              placeholder={t(
                "tenantResources.invitation.expiryDatePlaceholder"
              )}
              style={{ width: "100%" }}
              disabledDate={(current) => {
                if (!current) return false;
                return current < dayjs().startOf("day");
              }}
            />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
