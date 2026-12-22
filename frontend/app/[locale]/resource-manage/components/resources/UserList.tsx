// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";

import { getRoleColor } from "@/lib/auth";
import log from "@/lib/logger";
import { hasRole, roleLabelKey } from "@/lib/roles";
import { ASSET_OWNER_TENANT_ID, DEFAULT_TENANT_ID } from "@/const/auth";
import { ApiError } from "@/services/api";
import { getRoleOptions, type RoleSummary } from "@/services/roleService";
import {
  getAssignableRoles,
  type AssignableRoles,
} from "@/services/userService";

import { UserIdentityInput } from "@/components/auth/UserIdentityInput";
import { useUserDisplayName } from "@/hooks/auth/useUserDisplayName";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";

import React, {
  useMemo,
  useState,
  useEffect,
  useRef,
  useCallback,
} from "react";
import { Trans, useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import {
  Table,
  Button,
  Modal,
  Form,
  Input,
  Pagination,
  Select,
  message,
  Tag,
  Tooltip,
} from "antd";
import type { TableRef } from "antd/es/table";
import { ListChecks, Search, Trash2, Upload, X } from "lucide-react";
import { ColumnsType } from "antd/es/table";
import { useUserList } from "@/hooks/user/useUserList";
import { useGroupTree } from "@/hooks/group/useGroupTree";
import { buildDisplayNameMap } from "@/hooks/group/groupDisplay";
import GroupTreeSelect from "@/components/group/GroupTreeSelect";
import { useTablePageSize } from "@/hooks/useTablePageSize";
import { PAGE_SIZE_OPTIONS, PAGE_SIZE_SELECT_PROPS } from "@/lib/pagination";
import {
  updateUser,
  type User,
  type UpdateUserRequest,
} from "@/services/userService";
import { addUserToGroup, removeUserFromGroup } from "@/services/groupService";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";
import UserDeletionDialog from "./UserDeletionDialog";
import UserImportDrawer from "./UserImportDrawer";
import UserPasswordResetDialog from "./UserPasswordResetDialog";
import styles from "./UserList.module.css";

const MAX_BULK_USERS = 500;
const USER_TABLE_MIN_WIDTH = 700;
const USER_SELECTION_COLUMN_WIDTH = 32;
const USER_ACTION_COLUMN_WIDTH = 224;

const ROLE_CONFLICT_KEYS = new Map([
  [
    "Cannot remove your own ADMIN role",
    "tenantResources.users.ownAdminRoleLocked",
  ],
  [
    "Cannot remove the last active tenant administrator",
    "tenantResources.users.lastAdminRoleLocked",
  ],
  [
    "Tenant administrator limit reached",
    "tenantResources.users.adminLimitReached",
  ],
]);

export default function UserList({
  tenantId,
  readOnly = false,
  refreshKey,
}: {
  tenantId: string | null;
  readOnly?: boolean;
  refreshKey?: number;
}) {
  const { t } = useTranslation("common");
  const displayName = useUserDisplayName();
  const queryClient = useQueryClient();
  const { user, refetch: refreshAuthorization } = useAuthorizationContext();
  const canManage =
    !readOnly &&
    (hasRole(user, "SU") ||
      (hasRole(user, "ADMIN") && user?.tenantId === tenantId));
  // Role options (custom names included) load for the same gate as management.
  const canManageUsers = canManage;
  const canImport =
    canManage &&
    !!tenantId &&
    tenantId !== ASSET_OWNER_TENANT_ID &&
    tenantId !== DEFAULT_TENANT_ID;
  const isSuperAdmin = hasRole(user, "SU");

  // Pagination state
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useTablePageSize("resource-manage.users");
  const [keyword, setKeyword] = useState("");
  const [roleFilters, setRoleFilters] = useState<string[]>([]);
  const [groupFilters, setGroupFilters] = useState<number[]>([]);
  const [roleOptionList, setRoleOptionList] = useState<RoleSummary[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [deletion, setDeletion] = useState<{
    userIds: string[];
    singleUserName?: string;
    ownerLabels?: Record<string, string>;
  } | null>(null);
  const [resetTarget, setResetTarget] = useState<User | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const tableRef = useRef<TableRef>(null);

  const { data, isLoading, refetch } = useUserList(tenantId, page, pageSize, {
    search: keyword,
    roles: roleFilters,
    groupIds: groupFilters,
  });
  const { flat: groupTreeFlat } = useGroupTree(tenantId);
  const groupDisplayNameMap = useMemo(
    () => buildDisplayNameMap(groupTreeFlat),
    [groupTreeFlat]
  );
  const groupFilterOptions = useMemo(
    () =>
      [...groupTreeFlat]
        .sort(
          (a, b) =>
            (b.created_at ?? "").localeCompare(a.created_at ?? "") ||
            b.group_id - a.group_id
        )
        .map((group) => ({
          label: groupDisplayNameMap.get(group.group_id) ?? group.group_name,
          value: group.group_id,
        })),
    [groupDisplayNameMap, groupTreeFlat]
  );
  // Membership rows can still carry IDs of groups deleted after the row was
  // written. The picker drops them from its value, so the submitted selection
  // never contains them either; keep the previous side of the diff on the same
  // footing, otherwise the stale ID lands in `toRemove` and the membership
  // endpoint answers 404 for a group that no longer exists, failing the whole
  // save.
  const liveGroupIds = useMemo(
    () => new Set(groupTreeFlat.map((group) => group.group_id)),
    [groupTreeFlat]
  );

  // A removed user or a changed membership also changes what the Groups tab
  // shows: the member count of every group in the tree and the member lists.
  // Those are separate queries that this tab's own refetch does not touch.
  const invalidateGroupQueries = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ["group-tree"] });
    queryClient.invalidateQueries({ queryKey: ["group-members"] });
  }, [queryClient]);

  // Reset page to 1 when tenantId changes
  useEffect(() => {
    setPage(1);
    setKeyword("");
    setRoleFilters([]);
    setGroupFilters([]);
    setSelectedIds([]);
    setDeletion(null);
    setResetTarget(null);
    setImportOpen(false);
  }, [tenantId]);

  const resetPageSelection = () => {
    tableRef.current?.scrollTo({ top: 0 });
    setPage(1);
    setSelectedIds([]);
  };

  const resetFilters = () => {
    resetPageSelection();
    setKeyword("");
    setRoleFilters([]);
    setGroupFilters([]);
  };

  // Trigger refetch when refreshKey changes
  useEffect(() => {
    if (refreshKey && refreshKey > 0 && tenantId) {
      refetch();
    }
  }, [refreshKey, tenantId, refetch]);

  // Role choices come from the role options endpoint so custom roles show
  // their administrator-defined names and can be filtered like built-ins.
  useEffect(() => {
    if (!tenantId || !canManageUsers) {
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
  }, [tenantId, canManageUsers, refreshKey]);

  const roleNames = useMemo(() => {
    const names = new Map(roleOptionList.map((role) => [role.role_id, role.role_name]));
    for (const member of data?.users ?? []) {
      Object.entries(member.role_names ?? {}).forEach(([code, name]) => names.set(code, name));
    }
    return names;
  }, [data?.users, roleOptionList]);

  const roleLabel = (role: string) => {
    const key = roleLabelKey(role);
    return key ? t(key) : (roleNames.get(role) ?? role);
  };

  const users = data?.users || [];
  const total = data?.total || 0;
  const [editingUser, setEditingUser] = useState<User | null>(null);
  const editingUserRef = useRef(editingUser);
  editingUserRef.current = editingUser;
  const [roleOptions, setRoleOptions] = useState<AssignableRoles | null>(null);
  const [modalVisible, setModalVisible] = useState(false);
  const [form] = Form.useForm();

  const showUserError = (error: unknown, fallbackKey: string) => {
    log.warn("User management request failed", error);
    const limitMessage = getTenantResourceLimitMessage(error, t);
    if (limitMessage) {
      message.error(limitMessage);
      return;
    }
    if (error instanceof ApiError && Number(error.code) === 403) {
      message.error(t("errorCode.000201"));
      return;
    }
    const conflictKey =
      error instanceof ApiError && Number(error.code) === 409
        ? ROLE_CONFLICT_KEYS.get(error.message)
        : undefined;
    message.error(t(conflictKey ?? fallbackKey));
  };

  const openEdit = async (u: User) => {
    setRoleOptions(null);
    try {
      setRoleOptions(await getAssignableRoles(u.id));
    } catch (error) {
      showUserError(error, "tenantResources.users.loadRolesFailed");
      return;
    }
    setEditingUser(u);
    // Memberships are ID-driven: duplicate names under different parents
    // must not be resolved by name matching.
    form.setFieldsValue({
      username: u.username,
      roles: u.roles ?? [u.role],
      group_ids: u.group_ids ?? [],
    });
    setModalVisible(true);
  };

  const handleDeleted = (deleted: string[]) => {
    setDeletion(null);
    invalidateGroupQueries();
    message.success(
      t("tenantResources.users.batchDeleted", { count: deleted.length })
    );
    const lastPage = Math.max(
      1,
      Math.ceil((total - deleted.length) / pageSize)
    );
    if (lastPage < page) {
      setSelectedIds([]);
      setPage(lastPage);
    } else {
      const removed = new Set(deleted);
      setSelectedIds((selected) => selected.filter((id) => !removed.has(id)));
      void refetch();
    }
  };

  const handleSubmit = async () => {
    try {
      const values = await form.validateFields();
      if (!tenantId) {
        message.error(t("common.noTenantSelected"));
        return;
      }

      if (editingUserRef.current) {
        const eu = editingUserRef.current;
        const updateData: UpdateUserRequest = {
          roles: values.roles,
        };
        await updateUser(eu.id.toString(), updateData);
        if (eu.id === user?.id) await refreshAuthorization();

        // Sync group membership changes against the backend-provided IDs.
        const selectedGroupIds: number[] = values.group_ids || [];
        const previousGroupIds = eu.group_ids ?? [];

        const toAdd = selectedGroupIds.filter(
          (id) => !previousGroupIds.includes(id) && liveGroupIds.has(id)
        );
        const toRemove = previousGroupIds.filter(
          (id) => !selectedGroupIds.includes(id) && liveGroupIds.has(id)
        );

        try {
          // Add first: a full target group refuses the addition and the user keeps every old group.
          await Promise.all(toAdd.map((gid) => addUserToGroup(gid, eu.id)));
          await Promise.all(
            toRemove.map((gid) => removeUserFromGroup(gid, eu.id))
          );
        } finally {
          // Requests may have changed a membership; refresh the Groups tab counts.
          invalidateGroupQueries();
        }

        message.success(t("tenantResources.users.updated"));
      }
      setModalVisible(false);
      form.resetFields();
      refetch();
    } catch (err: any) {
      if (err?.errorFields) return;
      showUserError(
        err,
        err instanceof ApiError && Number(err.code) === 409
          ? "tenantResources.users.roleConflict"
          : "tenantResources.users.updateFailed"
      );
    }
  };

  const fixedColumnWidth = canManage
    ? USER_SELECTION_COLUMN_WIDTH + USER_ACTION_COLUMN_WIDTH
    : 0;
  const dataColumnSpace = `max(${USER_TABLE_MIN_WIDTH}px, 100cqi) - ${fixedColumnWidth}px`;

  const columns: ColumnsType<User> = useMemo(
    () => [
      {
        title: t("tenantResources.users.email"),
        key: "email",
        width: `calc((${dataColumnSpace}) * 0.31)`,
        render: (_, record) => (
          <span className="[overflow-wrap:anywhere]">
            {record.email || record.username || "-"}
          </span>
        ),
      },
      {
        title: t("common.username"),
        dataIndex: "display_name",
        key: "display_name",
        width: `calc((${dataColumnSpace}) * 0.26)`,
        render: (name: string | undefined, record: User) => (
          <span className="font-medium [overflow-wrap:anywhere]">
            {name?.trim() || displayName(record.cas_username, "-")}
          </span>
        ),
      },
      {
        title: t("tenantResources.users.role"),
        dataIndex: "role",
        key: "role",
        render: (role: string, record: User) => {
          const roles = record.roles ?? [role];
          const visible = roles.slice(0, 2);
          const hidden = roles.slice(2);
          return (
            <div className={styles.roleTags}>
              {visible.map((value) => (
                <Tag
                  key={value}
                  color={roleLabelKey(value) ? getRoleColor(value) : "blue"}
                  className={styles.roleTag}
                >
                  {roleLabel(value)}
                </Tag>
              ))}
              {hidden.length > 0 && (
                <Tooltip title={hidden.map(roleLabel).join("、")}>
                  <Tag bordered className={styles.roleTag}>+{hidden.length}</Tag>
                </Tooltip>
              )}
            </div>
          );
        },
        width: `calc((${dataColumnSpace}) * 0.19)`,
      },
      {
        title: t("tenantResources.users.userGroup"),
        dataIndex: "group_ids",
        key: "group_ids",
        render: (groupIds: number[] | undefined) => {
          if (!groupIds || groupIds.length === 0) {
            return "-";
          }
          // A membership row may still reference a group deleted later;
          // showing its raw ID would leak an internal identifier instead of a
          // name the reader can recognise, so unresolved IDs are dropped. An
          // entirely unresolved row falls back to "-" rather than an empty cell.
          const resolved = groupIds.flatMap((id) => {
            const name = groupDisplayNameMap.get(id);
            return name ? [{ id, name }] : [];
          });
          if (resolved.length === 0) {
            return "-";
          }
          return (
            <div className="flex flex-wrap gap-1">
              {resolved.map(({ id, name }) => (
                <Tag key={id} color="geekblue">
                  {name}
                </Tag>
              ))}
            </div>
          );
        },
        width: `calc((${dataColumnSpace}) * 0.24)`,
      },
      {
        title: t("common.actions"),
        key: "actions",
        render: (_, record) => {
          const roles = record.roles ?? [record.role];
          const isSelf = record.id === user?.id;
          const canDelete = !isSelf && !hasRole(roles, "SU", "ASSET_OWNER");
          const canReset =
            !isSelf &&
            !hasRole(roles, "SU") &&
            (isSuperAdmin || !hasRole(roles, "ADMIN", "ASSET_OWNER"));
          return (
            <div className={styles.rowActions}>
              <Button
                className={styles.rowAction}
                type="link"
                size="small"
                disabled={hasRole(roles, "SU", "ASSET_OWNER")}
                onClick={() => void openEdit(record)}
              >
                {t("common.edit")}
              </Button>
              <Button
                className={styles.rowAction}
                type="link"
                size="small"
                disabled={!canReset}
                onClick={() => setResetTarget(record)}
              >
                {t("tenantResources.users.resetPassword")}
              </Button>
              <Button
                className={styles.rowAction}
                type="link"
                size="small"
                danger
                disabled={!canDelete}
                onClick={() =>
                  setDeletion({
                    userIds: [record.id],
                    singleUserName: displayName(
                      record.cas_username,
                      record.username
                    ),
                  })
                }
              >
                {t("common.delete")}
              </Button>
            </div>
          );
        },
        width: USER_ACTION_COLUMN_WIDTH,
      },
    ],
    [
      dataColumnSpace,
      displayName,
      groupDisplayNameMap,
      isSuperAdmin,
      roleNames,
      t,
      user?.id,
    ]
  );
  const visibleColumns = canManage
    ? columns
    : columns.filter((column) => column.key !== "actions");
  const searchLabel = t(
    user?.authProvider === "cas"
      ? "tenantResources.users.searchUsernameOrEmail"
      : "tenantResources.users.searchPlaceholder"
  );

  const handlePageChange = (newPage: number, newPageSize: number) => {
    tableRef.current?.scrollTo({ top: 0 });
    setSelectedIds([]);
    setPage(newPage);
    if (newPageSize !== pageSize) {
      setPageSize(newPageSize);
      setPage(1);
    }
  };

  return (
    <div
      className={`${styles.list} flex h-full min-h-0 flex-col overflow-hidden`}
    >
      <div className={`${styles.toolbar} mb-4 shrink-0`}>
        <div className={styles.query}>
          <Input
            allowClear
            prefix={
              <Search size={16} className={styles.searchIcon} aria-hidden />
            }
            value={keyword}
            onChange={(event) => {
              resetPageSelection();
              setKeyword(event.target.value);
            }}
            aria-label={searchLabel}
            placeholder={searchLabel}
            className={styles.search}
          />
          {canImport && (
            <Button
              className={styles.toolbarButton}
              icon={<Upload size={16} aria-hidden />}
              onClick={() => setImportOpen(true)}
            >
              {t("tenantResources.userImport.title")}
            </Button>
          )}
        </div>
        <div className={styles.filters}>
          <Select
            mode="multiple"
            allowClear
            maxTagCount={roleFilters.length > 1 ? 0 : 1}
            maxTagTextLength={12}
            maxTagPlaceholder={(selected) =>
              `${t("tenantResources.users.role")} ${selected.length}`
            }
            aria-label={t("tenantResources.users.filterRole")}
            value={roleFilters}
            onChange={(values) => {
              resetPageSelection();
              setRoleFilters(values);
            }}
            options={(canManageUsers
              ? roleOptionList.map((item) => item.role_id)
              : Array.from(new Set(["ADMIN", "DEV", "USER", "OPS", ...roleNames.keys(), ...roleFilters]))
            ).map((value) => ({ label: roleLabel(value), value }))}
            placeholder={t("tenantResources.users.role")}
            className={styles.roleFilter}
          />
          <Select
            mode="multiple"
            allowClear
            maxTagCount={groupFilters.length > 1 ? 0 : 1}
            maxTagTextLength={12}
            maxTagPlaceholder={(selected) =>
              `${t("tenantResources.tabs.groups")} ${selected.length}`
            }
            aria-label={t("tenantResources.users.filterGroup")}
            value={groupFilters}
            onChange={(values) => {
              resetPageSelection();
              setGroupFilters(values);
            }}
            options={groupFilterOptions}
            placeholder={t("tenantResources.tabs.groups")}
            className={styles.groupFilter}
            showSearch
            optionFilterProp="label"
          />
          <Button
            className={styles.clearFilters}
            type="link"
            disabled={
              !keyword && roleFilters.length === 0 && groupFilters.length === 0
            }
            onClick={resetFilters}
          >
            {t("tenantResources.users.clearFilters")}
          </Button>
        </div>
      </div>
      <Table
        ref={tableRef}
        className={styles.table}
        styles={{
          content: { containerType: "inline-size" },
          title: { padding: 0 },
        }}
        size="small"
        tableLayout="fixed"
        title={
          canManage && selectedIds.length > 0
            ? () => (
                <div className={styles.selectionBar}>
                  <span className={styles.selectionSummary} role="status">
                    <ListChecks size={16} aria-hidden />
                    <span>
                      <Trans
                        t={t}
                        i18nKey="tenantResources.users.selectedCount"
                        count={selectedIds.length}
                      />
                    </span>
                  </span>
                  <div className={styles.selectionActions}>
                    <Button
                      type="text"
                      icon={<X size={14} aria-hidden />}
                      onClick={() => setSelectedIds([])}
                    >
                      {t("tenantResources.users.clearSelection")}
                    </Button>
                    <Button
                      type="text"
                      className={styles.selectionDelete}
                      icon={<Trash2 size={14} aria-hidden />}
                      onClick={() =>
                        setDeletion({
                          userIds: selectedIds,
                          ownerLabels: Object.fromEntries(
                            users
                              .filter(({ id }) => selectedIds.includes(id))
                              .map((record) => {
                                const email = record.email || record.username;
                                const name =
                                  record.display_name ||
                                  displayName(record.cas_username, email);
                                return [
                                  record.id,
                                  email && name !== email
                                    ? `${name} (${email})`
                                    : name,
                                ];
                              })
                          ),
                        })
                      }
                    >
                      {t("tenantResources.users.batchDelete")}
                    </Button>
                  </div>
                </div>
              )
            : undefined
        }
        rowSelection={
          canManage
            ? {
                columnWidth: USER_SELECTION_COLUMN_WIDTH,
                selectedRowKeys: selectedIds,
                getCheckboxProps: (record) => ({
                  disabled:
                    record.id === user?.id ||
                    hasRole(record.roles ?? [record.role], "SU", "ASSET_OWNER"),
                }),
                onChange: (keys) => {
                  if (keys.length > MAX_BULK_USERS) {
                    message.warning(
                      t("tenantResources.users.bulkLimit", {
                        count: MAX_BULK_USERS,
                      })
                    );
                    return;
                  }
                  setSelectedIds(keys.map(String));
                },
              }
            : undefined
        }
        dataSource={users}
        columns={visibleColumns}
        rowKey={(r) => String(r.id)}
        loading={isLoading}
        pagination={false}
        scroll={{ x: USER_TABLE_MIN_WIDTH, y: "100%" }}
      />
      <Pagination
        className={styles.pagination}
        size="small"
        align="end"
        current={page}
        pageSize={pageSize}
        total={total}
        showSizeChanger={PAGE_SIZE_SELECT_PROPS}
        pageSizeOptions={PAGE_SIZE_OPTIONS}
        onChange={handlePageChange}
      />
      {canImport && tenantId && importOpen && (
        <UserImportDrawer
          key={tenantId}
          tenantId={tenantId}
          onClose={() => setImportOpen(false)}
          onImported={() => {
            setSelectedIds([]);
            void refetch();
            invalidateGroupQueries();
          }}
        />
      )}
      {canManage && tenantId && deletion && (
        <UserDeletionDialog
          tenantId={tenantId}
          userIds={deletion.userIds}
          singleUserName={deletion.singleUserName}
          ownerLabels={deletion.ownerLabels}
          onCancel={() => setDeletion(null)}
          onDeleted={handleDeleted}
        />
      )}
      {canManage && resetTarget && (
        <UserPasswordResetDialog
          userId={resetTarget.id}
          targetEmail={resetTarget.email || resetTarget.username}
          onClose={() => setResetTarget(null)}
        />
      )}
      <Modal
        title={t("tenantResources.users.editUser")}
        open={modalVisible}
        onOk={handleSubmit}
        onCancel={() => setModalVisible(false)}
        okText={t("common.confirm")}
        cancelText={t("common.cancel")}
      >
        <Form layout="vertical" form={form}>
          <Form.Item name="username" label={t("common.email")}>
            <UserIdentityInput
              casUsername={editingUser?.cas_username}
              disabled={!!editingUser}
              placeholder={t("tenantResources.users.enterEmail")}
            />
          </Form.Item>
          <Form.Item
            name="roles"
            label={t("tenantResources.users.role")}
            rules={[
              {
                required: true,
                type: "array",
                message: t("tenantResources.users.roleRequired"),
              },
            ]}
            extra={
              roleOptions?.locked_roles.includes("ADMIN")
                ? t("tenantResources.users.ownAdminRoleLocked")
                : undefined
            }
          >
            <Select
              mode="multiple"
              options={(roleOptions?.grantable_roles ?? []).map((value) => ({
                value,
                label: roleLabel(value),
                disabled: roleOptions?.locked_roles.includes(value),
              }))}
            />
          </Form.Item>
          <Form.Item
            name="group_ids"
            label={t("tenantResources.users.userGroup")}
          >
            <GroupTreeSelect
              multiple
              groups={groupTreeFlat}
              placeholder={t("tenantResources.groups.selectGroup")}
            />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
