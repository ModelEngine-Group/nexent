// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";

import { getRoleColor } from "@/lib/auth";
import log from "@/lib/logger";
import { isSuOrAssetOwner, isTenantAdmin, roleLabelKey } from "@/lib/roles";
import { ApiError } from "@/services/api";
import { getRoleOptions, type RoleSummary } from "@/services/roleService";
import {
  getAssignableRoles,
  type AssignableRoles,
} from "@/services/userService";

import { UserIdentity } from "@/components/auth/UserIdentity";
import { UserIdentityLabel } from "@/components/auth/UserIdentityLabel";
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
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import {
  Table,
  Button,
  Modal,
  Form,
  Input,
  Select,
  message,
  Tag,
  Tooltip,
} from "antd";
import { Edit, Trash2 } from "lucide-react";
import { ColumnsType } from "antd/es/table";
import { useUserList } from "@/hooks/user/useUserList";
import { useGroupList } from "@/hooks/group/useGroupList";
import { useGroupTree } from "@/hooks/group/useGroupTree";
import { buildDisplayNameMap } from "@/hooks/group/groupDisplay";
import { groupNameRules, trimGroupName } from "@/hooks/group/groupNameRules";
import GroupTreeSelect from "@/components/group/GroupTreeSelect";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import {
  updateUser,
  deleteUser,
  type User,
  type UpdateUserRequest,
} from "@/services/userService";
import {
  createGroup,
  addUserToGroup,
  removeUserFromGroup,
  type Group,
  type CreateGroupRequest,
} from "@/services/groupService";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";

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
  const { confirm } = useConfirmModal();
  const { t } = useTranslation("common");
  const displayName = useUserDisplayName();
  const queryClient = useQueryClient();
  const { user, refetch: refreshAuthorization } = useAuthorizationContext();
  // User create/edit/delete is reserved to tenant admins and super admins.
  const canManageUsers = !readOnly && isTenantAdmin(user);

  // Pagination state
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [keyword, setKeyword] = useState("");
  const [roleFilters, setRoleFilters] = useState<string[]>([]);
  const [groupFilters, setGroupFilters] = useState<number[]>([]);
  const [roleOptionList, setRoleOptionList] = useState<RoleSummary[]>([]);

  const { data, isLoading, refetch } = useUserList(tenantId, page, pageSize, {
    search: keyword,
    roles: roleFilters,
    groupIds: groupFilters,
  });
  const { data: groupsData } = useGroupList(tenantId);
  // Tree data drives the edit picker and the disambiguated group column.
  const { flat: groupTreeFlat } = useGroupTree(tenantId);
  const groupDisplayNameMap = useMemo(
    () => buildDisplayNameMap(groupTreeFlat),
    [groupTreeFlat]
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
  }, [tenantId]);

  const resetFilters = () => {
    setPage(1);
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
  const groups = groupsData?.groups || [];
  const [editingUser, setEditingUser] = useState<User | null>(null);
  const editingUserRef = useRef(editingUser);
  editingUserRef.current = editingUser;
  const [roleOptions, setRoleOptions] = useState<AssignableRoles | null>(null);
  const [modalVisible, setModalVisible] = useState(false);
  const [createGroupModalVisible, setCreateGroupModalVisible] = useState(false);

  const [form] = Form.useForm();
  const [groupForm] = Form.useForm();

  const openCreateGroup = () => {
    groupForm.resetFields();
    setCreateGroupModalVisible(true);
  };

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

  const handleDelete = async (id: string) => {
    try {
      await deleteUser(id.toString());
      message.success(t("tenantResources.users.deleted"));
      refetch();
      invalidateGroupQueries();
    } catch (error) {
      showUserError(error, "tenantResources.users.deleteFailed");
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

  const handleCreateGroup = async () => {
    try {
      const values = await groupForm.validateFields();
      if (!tenantId) throw new Error("No tenant selected");

      const groupData: CreateGroupRequest = {
        // The name is sent in the form the backend stores it.
        group_name: trimGroupName(values.name),
        group_description: values.description,
      };

      const createdGroup = await createGroup(tenantId, groupData);
      message.success(t("tenantResources.groups.created"));

      setCreateGroupModalVisible(false);
      groupForm.resetFields();

      // Refresh groups list
      // Note: useGroupList will automatically refetch on tenant change
    } catch (err: any) {
      message.error(
        getTenantResourceLimitMessage(err, t) ||
          err?.message ||
          err?.response?.data?.message ||
          t("common.unknownError")
      );
    }
  };

  const columns: ColumnsType<User> = useMemo(
    () => [
      {
        title: <UserIdentityLabel emailLabelKey="common.email" />,
        dataIndex: "username",
        key: "username",
        render: (value: string, record: User) => (
          <UserIdentity
            casUsername={record.cas_username}
            fallback={value || "-"}
          />
        ),
        width: "30%",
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
            <div className="flex flex-wrap items-center gap-1">
              {visible.map((value) => (
                <Tag
                  key={value}
                  color={roleLabelKey(value) ? getRoleColor(value) : "blue"}
                >
                  {roleLabel(value)}
                </Tag>
              ))}
              {hidden.length > 0 && (
                <Tooltip title={hidden.map(roleLabel).join("、")}>
                  <Tag bordered>+{hidden.length}</Tag>
                </Tooltip>
              )}
            </div>
          );
        },
        width: "20%",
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
        width: "20%",
      },
      {
        title: t("common.actions"),
        key: "actions",
        render: (_, record) => (
          <div className="flex items-center space-x-2">
            <Tooltip title={t("tenantResources.users.editUser")}>
              <Button
                type="text"
                aria-label={t("tenantResources.users.editUser")}
                icon={<Edit className="h-4 w-4" />}
                disabled={isSuOrAssetOwner(record.roles ?? [record.role])}
                onClick={() => openEdit(record)}
                size="small"
              />
            </Tooltip>
            <Tooltip title={t("tenantResources.users.deleteUser")}>
              <Button
                type="text"
                danger
                aria-label={t("tenantResources.users.deleteUser")}
                disabled={
                  record.id === user?.id ||
                  isSuOrAssetOwner(record.roles ?? [record.role])
                }
                icon={<Trash2 className="h-4 w-4" />}
                size="small"
                onClick={() =>
                  confirm({
                    title: t("tenantResources.users.confirmDelete", {
                      name: displayName(record.cas_username, record.username),
                    }),
                    content: "",
                    okText: t("common.confirm"),
                    cancelText: t("common.cancel"),
                    onOk: () => handleDelete(record.id),
                  })
                }
              />
            </Tooltip>
          </div>
        ),
        width: "30%",
      },
    ],
    [displayName, roleNames, t, user?.id, groupDisplayNameMap]
  );
  const visibleColumns = canManageUsers
    ? columns
    : columns.filter((column) => column.key !== "actions");

  const handlePageChange = (newPage: number, newPageSize: number) => {
    setPage(newPage);
    if (newPageSize !== pageSize) {
      setPageSize(newPageSize);
      setPage(1);
    }
  };

  return (
    <div className="flex flex-col h-full overflow-hidden">
      <div className="mb-4 flex items-center gap-3">
        <Input.Search
          allowClear
          value={keyword}
          onChange={(event) => {
            setPage(1);
            setKeyword(event.target.value);
          }}
          placeholder={t(
            user?.authProvider === "cas"
              ? "tenantResources.users.searchUsernameOrEmail"
              : "tenantResources.users.searchPlaceholder"
          )}
          className="w-56"
        />
        <Select
          mode="multiple"
          allowClear
          value={roleFilters}
          onChange={(values) => {
            setPage(1);
            setRoleFilters(values);
          }}
          options={(canManageUsers
            ? roleOptionList.map((item) => item.role_id)
            : Array.from(new Set(["ADMIN", "DEV", "USER", "OPS", ...roleNames.keys(), ...roleFilters]))
          ).map((value) => ({ label: roleLabel(value), value }))}
          placeholder={t("tenantResources.users.filterRole")}
          className="w-40"
        />
        <Select
          mode="multiple"
          allowClear
          value={groupFilters}
          onChange={(values) => {
            setPage(1);
            setGroupFilters(values);
          }}
          options={groups.map((group) => ({
            label: group.group_name,
            value: group.group_id,
          }))}
          placeholder={t("tenantResources.users.filterGroup")}
          className="w-52"
          showSearch
          optionFilterProp="label"
        />
        {(keyword || roleFilters.length > 0 || groupFilters.length > 0) && (
          <Button type="link" onClick={resetFilters}>
            {t("tenantResources.users.clearFilters")}
          </Button>
        )}
      </div>
      <Table
        dataSource={users}
        columns={visibleColumns}
        rowKey={(r) => String(r.id)}
        loading={isLoading}
        pagination={{
          current: page,
          pageSize: pageSize,
          total,
          onChange: handlePageChange,
        }}
        className="flex-1 [&_.ant-table]:h-full"
        scroll={{ y: "calc(100vh - 480px)" }}
      />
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

      {/* Create Group Modal */}
      <Modal
        title={t("tenantResources.groups.createGroup")}
        open={createGroupModalVisible}
        onOk={handleCreateGroup}
        onCancel={() => setCreateGroupModalVisible(false)}
        okText={t("common.confirm")}
        cancelText={t("common.cancel")}
      >
        <Form layout="vertical" form={groupForm}>
          <Form.Item
            name="name"
            label={t("tenantResources.groups.name")}
            rules={groupNameRules(t)}
          >
            <Input placeholder={t("tenantResources.groups.enterName")} />
          </Form.Item>
          <Form.Item name="description" label={t("common.description")}>
            <Input.TextArea
              placeholder={t("tenantResources.groups.enterDescription")}
              rows={3}
            />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
