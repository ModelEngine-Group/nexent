// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";

import { ResourceDenylistPanel } from "@/components/resource-picker/ResourceDenylistPanel";
import { effectiveRoles, hasRole, roleLabelKey } from "@/lib/roles";

import { UserIdentity } from "@/components/auth/UserIdentity";
import { UserIdentityLabel } from "@/components/auth/UserIdentityLabel";

import React, { useState, useEffect, useEffectEvent, useRef } from "react";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import {
  Row,
  Col,
  Tabs,
  Button,
  App,
  Modal,
  Form,
  Input,
  Switch,
  Spin,
  Pagination,
  Alert,
  Space,
  Divider,
  Tooltip,
} from "antd";
import {
  Users,
  Plus,
  Edit,
  Edit2,
  Building2,
  Trash2,
  AlertTriangle,
  CircleCheckBig,
  CircleOff,
  CircleDot,
  LoaderCircle,
} from "lucide-react";
import { motion } from "framer-motion";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { useTenantList } from "@/hooks/tenant/useTenantList";
import {
  type Tenant,
  createTenant,
  updateTenant,
  deleteTenant,
  getTenantUsers,
  getTenant,
} from "@/services/tenantService";
import { ApiError } from "@/services/api";
import {
  createInvitation,
  deleteInvitation,
} from "@/services/invitationService";
import { authService } from "@/services/authService";
import { fetchOfficialSkillsWithStatus } from "@/services/skillService";
import { InstallableSkill } from "@/types/agentConfig";
import UserList from "./resources/UserList";
import ApiKeyList from "./resources/ApiKeyList";
import GroupList from "./resources/GroupList";
import ModelList from "./resources/ModelList";
import TagList from "./resources/TagList";
import KnowledgeList from "./resources/KnowledgeList";
import InvitationList from "./resources/InvitationList";
import AgentList from "./resources/AgentList";
import TenantMemorySettingsTab from "./resources/TenantMemorySettingsTab";
import McpList from "./resources/McpList";
import SkillList from "./resources/SkillList";
import { useDeployment } from "@/components/providers/deploymentProvider";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";

import { Can } from "@/components/permission/Can";
import {
  getPasswordChecks,
  getStrengthLevel,
  validatePassword as validatePasswordUtil,
} from "@/lib/utils";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";

// Default page size for pagination
const DEFAULT_PAGE_SIZE = 20;

// Removed mockTenants - now using real data from API

export function TenantList({
  selected,
  onSelect,
  tenants,
  total,
  page,
  pageSize,
  totalPages,
  onPageChange,
  onTenantsRefetch,
  loading,
  t,
  onUserListRefresh,
  onInvitationListRefresh,
  locale,
}: {
  selected: string | null;
  onSelect: (id: string) => void;
  tenants: Tenant[];
  total?: number;
  page?: number;
  pageSize?: number;
  totalPages?: number;
  onPageChange?: (page: number) => void;
  onTenantsRefetch: () => Promise<unknown>;
  loading?: boolean;
  t: TFunction;
  onUserListRefresh?: () => void;
  onInvitationListRefresh?: () => void;
  locale?: string;
}) {
  const [editingTenant, setEditingTenant] = useState<Tenant | null>(null);
  const [modalVisible, setModalVisible] = useState(false);
  const [form] = Form.useForm();

  // State for generate admin account feature
  const [generateAdminAccount, setGenerateAdminAccount] = useState(false);

  // Delete modal state
  const [deleteModalVisible, setDeleteModalVisible] = useState(false);
  const [deletingTenant, setDeletingTenant] = useState<Tenant | null>(null);
  const [tenantUsers, setTenantUsers] = useState<any[]>([]);
  const [deleteLoading, setDeleteLoading] = useState(false);
  // Tracks the delete confirmation request itself so the OK button shows
  // feedback and cannot be double-submitted while the request is in flight.
  const [deleteConfirming, setDeleteConfirming] = useState(false);
  // Inline failure feedback; the modal stays open so the user can retry.
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const { message } = App.useApp();

  // State for auto-install official skills feature
  const [installOfficialSkills, setInstallOfficialSkills] = useState(false);
  const [installableSkills, setInstallableSkills] = useState<
    InstallableSkill[]
  >([]);
  const [selectedSkillIds, setSelectedSkillIds] = useState<Set<string>>(
    new Set()
  );
  const [skillsLoading, setSkillsLoading] = useState(false);
  // Tracks which skills are currently being installed (per-skill async flow)
  const [installingSkills, setInstallingSkills] = useState<Set<string>>(
    new Set()
  );
  // Tracks which skills have completed installation in the current session
  const [installedSkills, setInstalledSkills] = useState<Set<string>>(
    new Set()
  );

  // Password validation state for admin account
  const [adminPasswordValue, setAdminPasswordValue] = useState("");
  const [adminPasswordError, setAdminPasswordError] = useState<{
    target: "adminPassword" | "confirmAdminPassword" | "";
    message: string;
  }>({ target: "", message: "" });

  const showSkillLoadError = useEffectEvent(() => {
    message.error(t("tenantResources.skills.loadFailed"));
  });

  // Fetch official skills when install switch is toggled on
  useEffect(() => {
    if (!installOfficialSkills) return;

    let cancelled = false;
    setSkillsLoading(true);
    fetchOfficialSkillsWithStatus()
      .then((skills) => {
        if (cancelled) return;
        setInstallableSkills(skills);
        // Pre-select all installable skills by default
        const installableNames = new Set<string>();
        skills.forEach((s) => {
          if (s.status === "installable") {
            installableNames.add(s.name);
          }
        });
        setSelectedSkillIds(installableNames);
      })
      .catch(() => {
        if (!cancelled) {
          showSkillLoadError();
        }
      })
      .finally(() => {
        if (!cancelled) setSkillsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [installOfficialSkills]);

  const openCreate = () => {
    setEditingTenant(null);
    form.resetFields();
    setGenerateAdminAccount(false);
    setInstallOfficialSkills(false);
    setInstallableSkills([]);
    setSelectedSkillIds(new Set<string>());
    setInstallingSkills(new Set<string>());
    setInstalledSkills(new Set<string>());
    setAdminPasswordValue("");
    setAdminPasswordError({ target: "", message: "" });
    setModalVisible(true);
  };

  const openEdit = (tenant: Tenant) => {
    setEditingTenant(tenant);
    form.setFieldsValue({ name: tenant.tenant_name });
    setModalVisible(true);
  };

  // Handle delete button click - show warning modal with users list
  const handleDeleteClick = async (tenant: Tenant) => {
    setDeletingTenant(tenant);
    setDeleteLoading(true);
    setDeleteModalVisible(true);

    try {
      // Fetch users for this tenant
      const usersData = await getTenantUsers(tenant.tenant_id);
      setTenantUsers(usersData.users || []);
    } catch (error) {
      console.error("Failed to fetch tenant users:", error);
      setTenantUsers([]);
    } finally {
      setDeleteLoading(false);
    }
  };

  // Handle actual delete confirmation
  const handleDeleteConfirm = async () => {
    if (!deletingTenant) return;

    setDeleteError(null);
    setDeleteConfirming(true);

    // Stage 1: only the delete request. A non-404 failure keeps the modal
    // open with inline feedback; an idempotent 404 means the tenant is
    // already gone and is treated as deleted instead of trapping the user.
    let alreadyDeleted = false;
    try {
      await deleteTenant(deletingTenant.tenant_id);
    } catch (error) {
      if (error instanceof ApiError && Number(error.code) === 404) {
        alreadyDeleted = true;
      } else {
        setDeleteError(
          getTenantResourceLimitMessage(error, t) ||
            t("tenantResources.tenantDeleteFailed")
        );
        return;
      }
    } finally {
      setDeleteConfirming(false);
    }

    // The tenant is deleted (or was already gone): close immediately so a
    // later refresh failure cannot be mistaken for a failed delete.
    if (alreadyDeleted) {
      message.info(t("tenantResources.tenants.alreadyDeleted"));
    } else {
      message.success(t("tenantResources.tenants.deleted"));
    }
    setDeleteModalVisible(false);
    setDeletingTenant(null);
    setTenantUsers([]);

    // Stage 2: post-delete bookkeeping. A refresh failure only warns; the
    // delete itself has succeeded.
    try {
      await onTenantsRefetch();

      // Clear selection if the deleted tenant was selected
      // Use local tenants array which should be updated after refetch
      if (selected === deletingTenant.tenant_id) {
        const remainingTenants = tenants.filter(
          (t: Tenant) => t.tenant_id !== deletingTenant.tenant_id
        );
        if (remainingTenants.length > 0) {
          onSelect(remainingTenants[0].tenant_id);
        } else {
          onSelect("");
        }
      }
    } catch (error) {
      console.error("Failed to refresh tenant list after delete:", error);
      message.warning(t("tenantResources.tenants.refreshFailed"));
    }
  };

  // Close delete modal
  const handleDeleteCancel = () => {
    setDeleteModalVisible(false);
    setDeletingTenant(null);
    setTenantUsers([]);
    setDeleteError(null);
  };

  // Handle admin password input change
  const handleAdminPasswordChange = (
    e: React.ChangeEvent<HTMLInputElement>
  ) => {
    const value = e.target.value;
    setAdminPasswordValue(value);

    if (value && !validatePasswordUtil(value)) {
      setAdminPasswordError({
        target: "adminPassword",
        message:
          t("auth.passwordStrengthError") ||
          "Password must contain uppercase, lowercase, and digit",
      });
      return;
    }

    setAdminPasswordError({ target: "", message: "" });
    const confirmPassword = form.getFieldValue("confirmAdminPassword");
    if (confirmPassword && confirmPassword !== value) {
      setAdminPasswordError({
        target: "confirmAdminPassword",
        message: t("auth.passwordsDoNotMatch"),
      });
    }
  };

  // Handle confirm admin password input change
  const handleConfirmAdminPasswordChange = (
    e: React.ChangeEvent<HTMLInputElement>
  ) => {
    const value = e.target.value;
    const password = form.getFieldValue("adminPassword");

    if (password && !validatePasswordUtil(password)) {
      setAdminPasswordError({
        target: "adminPassword",
        message:
          t("auth.passwordStrengthError") ||
          "Password must contain uppercase, lowercase, and digit",
      });
      return;
    }

    if (value && value !== password) {
      setAdminPasswordError({
        target: "confirmAdminPassword",
        message: t("auth.passwordsDoNotMatch"),
      });
    } else {
      setAdminPasswordError({ target: "", message: "" });
    }
  };

  const handleSubmit = async () => {
    try {
      const values = await form.validateFields();

      if (editingTenant) {
        await updateTenant(editingTenant.tenant_id, {
          tenant_name: values.name,
        });
        // Refresh the tenant list to reflect the updated tenant name. The
        // mutation already succeeded, so a refresh failure must not be
        // reported as a failed update.
        try {
          await onTenantsRefetch();
        } catch (refreshError) {
          console.error(
            "Failed to refresh tenant list after update:",
            refreshError
          );
          message.warning(t("tenantResources.tenants.refreshFailed"));
        }
        message.success(t("tenantResources.tenants.updated"));
      } else {
        // Build skill_names list from selected skill names for backend ZIP-based installation
        const skillNamesToInstall =
          installOfficialSkills && selectedSkillIds.size > 0
            ? Array.from(selectedSkillIds)
            : undefined;

        // Create tenant (skills are installed via ZIP upload inside the backend)
        const newTenant = await createTenant({
          tenant_name: values.name,
          skill_names: skillNamesToInstall,
          locale,
        });
        // Refresh the tenant list to include the new tenant. The creation
        // already succeeded, so a refresh failure only warns.
        try {
          await onTenantsRefetch();
        } catch (refreshError) {
          console.error(
            "Failed to refresh tenant list after create:",
            refreshError
          );
          message.warning(t("tenantResources.tenants.refreshFailed"));
        }
        onSelect(newTenant.tenant_id);
        message.success(t("tenantResources.tenants.created"));

        // Trigger per-skill async tracking: mark all selected skills as "installing"
        // so the UI shows the loader-circle immediately. As each skill resolves
        // (already installed by backend or tracked here), it moves to "installed".
        if (installOfficialSkills && selectedSkillIds.size > 0) {
          const selectedNames = Array.from(selectedSkillIds);
          setInstallingSkills(new Set(selectedNames));
          // The backend has already installed the skills synchronously.
          // For UX, transition each skill to "installed" after a short delay
          // so the user sees the full flow: installable -> installing -> installed.
          selectedNames.forEach((name) => {
            setTimeout(() => {
              setInstallingSkills((prev) => {
                const next = new Set(prev);
                next.delete(name);
                return next;
              });
              setInstalledSkills((prev) => {
                const next = new Set(prev);
                next.add(name);
                return next;
              });
            }, 300);
          });
        }

        // If generate admin account is enabled, create invitation and register admin
        if (generateAdminAccount && values.adminEmail && values.adminPassword) {
          try {
            // Create invitation code with capacity=1 and code_type=ADMIN_INVITE
            const invitation = await createInvitation({
              tenant_id: newTenant.tenant_id,
              code_type: "ADMIN_INVITE",
              capacity: 1,
            });

            // Register admin account using the invitation code
            // Do not auto-login for tenant admin creation
            const signupResult = await authService.signUp(
              values.adminEmail,
              values.adminPassword,
              invitation.invitation_code,
              false
            );

            if (signupResult.error) {
              // Handle signup error
              const errorMsg = signupResult.error.message || "";
              const limitMessage = getTenantResourceLimitMessage(
                signupResult.error,
                t
              );
              if (limitMessage) {
                message.error(limitMessage);
              } else if (
                errorMsg.includes("already exists") ||
                errorMsg.includes("EMAIL_ALREADY_EXISTS")
              ) {
                message.error(t("tenantResources.tenants.emailAlreadyExists"));
              } else {
                message.error(
                  t("tenantResources.tenants.failedToCreateAdminAccount")
                );
              }
            } else {
              message.success(t("tenantResources.tenants.adminAccountCreated"));
              // Delete the invitation code after successful admin registration
              try {
                await deleteInvitation(invitation.invitation_code);
              } catch (deleteError) {
                // Log error but don't block the success flow
                console.warn(
                  "Failed to delete invitation code after admin registration:",
                  deleteError
                );
              }
              // Refresh user list and invitation list to show the newly created admin
              onUserListRefresh?.();
              onInvitationListRefresh?.();
            }
          } catch (adminError: any) {
            // Handle admin account creation error
            const errorMsg =
              adminError?.response?.data?.message || adminError?.message || "";
            const limitMessage = getTenantResourceLimitMessage(adminError, t);
            if (limitMessage) {
              message.error(limitMessage);
            } else if (
              errorMsg.includes("already exists") ||
              errorMsg.includes("EMAIL_ALREADY_EXISTS")
            ) {
              message.error(t("tenantResources.tenants.emailAlreadyExists"));
            } else {
              message.error(
                t("tenantResources.tenants.failedToCreateAdminAccount")
              );
            }
          }
        }
      }
      setModalVisible(false);
    } catch (err: any) {
      if (err?.errorFields) return;
      const errorMessage = err?.response?.data?.message || err?.message || "";
      const limitMessage = getTenantResourceLimitMessage(err, t);
      const nameConflictMatch = errorMessage.match(
        /Tenant with name '(.*)' already exists/i
      );

      if (nameConflictMatch && nameConflictMatch[1]) {
        // Extract the duplicate name and show translated error
        message.error(
          t("tenantResources.tenants.nameExists", {
            name: nameConflictMatch[1],
          })
        );
      } else if (errorMessage.includes("Tenant name cannot be empty")) {
        // Handle empty name error
        message.error(t("tenantResources.tenants.nameRequired"));
      } else {
        message.error(
          limitMessage || t("tenantResources.tenantOperationFailed")
        );
      }
    }
  };

  return (
    <div className="p-2">
      <div className="flex items-center justify-between mb-2 px-1">
        <div className="text-sm font-medium text-gray-600">
          {t("tenantResources.tenants.tenants")}
        </div>
        <Button
          type="text"
          size="small"
          icon={<Plus className="h-3 w-3" />}
          onClick={openCreate}
          className="p-1 hover:bg-gray-100 rounded"
        />
      </div>
      <div
        className="space-y-1 overflow-y-auto"
        style={{ maxHeight: "calc(100vh - 340px)" }}
      >
        {loading && (
          <div key="loading" className="p-4 text-center text-gray-500">
            <Spin size="small" /> {t("tenantResources.tenants.loading")}
          </div>
        )}
        {!loading && tenants.length === 0 && (
          <div key="empty" className="p-4 text-center text-gray-500">
            {t("tenantResources.tenants.empty")}
          </div>
        )}
        {!loading && tenants.length > 0 && (
          <>
            {tenants.map((tenant, index) => (
              <div
                key={tenant.tenant_id || `tenant-${index}`}
                className={`group p-2 rounded-md cursor-pointer transition-all ${
                  selected === tenant.tenant_id
                    ? "bg-blue-50 border border-blue-200"
                    : "hover:bg-gray-50"
                }`}
                onClick={() => onSelect(tenant.tenant_id)}
              >
                <div className="flex items-center justify-between">
                  <div className="flex-1">
                    {tenant.tenant_name || t("tenantResources.tenants.unnamed")}
                  </div>
                  <div className="opacity-0 group-hover:opacity-100 flex space-x-1">
                    <Button
                      type="text"
                      size="small"
                      icon={<Edit className="h-3 w-3" />}
                      onClick={(e) => {
                        e.stopPropagation();
                        openEdit(tenant);
                      }}
                      className="p-1 hover:bg-gray-200 rounded"
                    />
                    {/* Delete button - shows warning modal with users list */}
                    <Button
                      type="text"
                      size="small"
                      icon={<Trash2 className="h-3 w-3" />}
                      aria-label={t("tenantResources.tenants.deleteTenant")}
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDeleteClick(tenant);
                      }}
                      className="p-1 hover:bg-red-100 text-red-500 hover:text-red-600 rounded"
                    />
                  </div>
                </div>
              </div>
            ))}
          </>
        )}
      </div>

      {/* Pagination */}
      {total !== undefined && total > 0 && (
        <div className="p-2 flex justify-center">
          <Pagination
            current={page}
            pageSize={pageSize}
            total={total}
            onChange={onPageChange}
            showSizeChanger={false}
            size="small"
            hideOnSinglePage={true}
          />
        </div>
      )}

      {/* Tenant Modal */}
      <Modal
        title={
          editingTenant
            ? t("tenantResources.tenants.editTenant")
            : t("tenantResources.tenants.createTenant")
        }
        open={modalVisible}
        onOk={handleSubmit}
        onCancel={() => setModalVisible(false)}
        okText={t("common.confirm")}
        cancelText={t("common.cancel")}
      >
        <Form
          layout="vertical"
          form={form}
          autoComplete="off"
          style={{ marginBottom: -12 }}
        >
          <Form.Item
            name="name"
            label={t("tenantResources.tenants.name")}
            rules={[
              {
                required: true,
                message: t("common.required"),
              },
            ]}
          >
            <Input placeholder={t("tenantResources.tenants.namePlaceholder")} />
          </Form.Item>

          {/* Generate Admin Account Switch - Only show in create mode */}
          {!editingTenant && (
            <>
              <Form.Item labelCol={{ span: 24 }} wrapperCol={{ span: 24 }}>
                <div className="flex items-center justify-between">
                  <span>
                    {t("tenantResources.tenants.generateAdminAccount")}
                  </span>
                  <Switch
                    checked={generateAdminAccount}
                    onChange={(checked) => {
                      setGenerateAdminAccount(checked);
                      if (!checked) {
                        form.resetFields([
                          "adminEmail",
                          "adminPassword",
                          "confirmAdminPassword",
                        ]);
                      }
                    }}
                  />
                </div>
              </Form.Item>

              {/* Admin account fields - show when switch is enabled */}
              {generateAdminAccount && (
                <>
                  <Form.Item
                    name="adminEmail"
                    label={t("tenantResources.tenants.adminEmail")}
                    rules={[
                      {
                        required: true,
                        message: t(
                          "tenantResources.tenants.adminEmailRequired"
                        ),
                      },
                      {
                        type: "email",
                        message: t(
                          "tenantResources.tenants.invalidEmailFormat"
                        ),
                      },
                    ]}
                  >
                    <Input
                      placeholder={t("tenantResources.tenants.adminEmail")}
                      autoComplete="new-email"
                    />
                  </Form.Item>

                  <Form.Item
                    name="adminPassword"
                    label={t("tenantResources.tenants.adminPassword")}
                    validateStatus={
                      adminPasswordError.target === "adminPassword"
                        ? "error"
                        : ""
                    }
                    help={
                      form.getFieldError("adminPassword").length
                        ? undefined
                        : adminPasswordError.target === "adminPassword"
                          ? adminPasswordError.message
                          : undefined
                    }
                    rules={[
                      {
                        required: true,
                        message: t(
                          "tenantResources.tenants.adminPasswordRequired"
                        ),
                      },
                      {
                        validator: (_, value) => {
                          if (!value) return Promise.resolve();
                          if (!validatePasswordUtil(value)) {
                            return Promise.reject(
                              new Error(
                                t("auth.passwordStrengthError") ||
                                  "Password must contain uppercase, lowercase, and digit"
                              )
                            );
                          }
                          return Promise.resolve();
                        },
                      },
                    ]}
                    hasFeedback
                  >
                    <Input.Password
                      placeholder={t("tenantResources.tenants.adminPassword")}
                      autoComplete="new-password"
                      onChange={handleAdminPasswordChange}
                    />
                  </Form.Item>

                  {/* Password Strength Indicator */}
                  {adminPasswordValue &&
                    generateAdminAccount &&
                    (() => {
                      const checks = getPasswordChecks(adminPasswordValue);
                      const levelInfo = getStrengthLevel(adminPasswordValue, t);
                      return (
                        <div className="mb-4">
                          <div className="flex items-center justify-between mb-1">
                            <span className="text-xs text-gray-500">
                              {t("auth.passwordStrength") ||
                                "Password strength"}
                            </span>
                            <span
                              className="text-xs font-medium"
                              style={{ color: levelInfo.color }}
                            >
                              {levelInfo.label}
                            </span>
                          </div>
                          <div className="flex gap-1">
                            {[0, 1, 2, 3].map((level) => (
                              <div
                                key={level}
                                className="h-1 flex-1 rounded-full transition-colors"
                                style={{
                                  backgroundColor:
                                    level <= levelInfo.level
                                      ? levelInfo.color
                                      : "#e5e7eb",
                                }}
                              />
                            ))}
                          </div>
                        </div>
                      );
                    })()}

                  <Form.Item
                    name="confirmAdminPassword"
                    label={t("tenantResources.tenants.confirmAdminPassword")}
                    validateStatus={
                      adminPasswordError.target === "confirmAdminPassword"
                        ? "error"
                        : ""
                    }
                    help={
                      form.getFieldError("confirmAdminPassword").length
                        ? undefined
                        : adminPasswordError.target === "confirmAdminPassword"
                          ? adminPasswordError.message
                          : undefined
                    }
                    dependencies={["adminPassword"]}
                    rules={[
                      {
                        required: true,
                        message: t(
                          "tenantResources.tenants.adminPasswordRequired"
                        ),
                      },
                      ({ getFieldValue }) => ({
                        validator(_, value) {
                          const password = getFieldValue("adminPassword");
                          if (password && !validatePasswordUtil(password)) {
                            setAdminPasswordError({
                              target: "adminPassword",
                              message:
                                t("auth.passwordStrengthError") ||
                                "Password must contain uppercase, lowercase, and digit",
                            });
                            return Promise.reject(
                              new Error(
                                t("auth.passwordStrengthError") ||
                                  "Password must contain uppercase, lowercase, and digit"
                              )
                            );
                          }
                          if (
                            !value ||
                            getFieldValue("adminPassword") === value
                          ) {
                            return Promise.resolve();
                          }
                          return Promise.reject(
                            new Error(
                              t("tenantResources.tenants.passwordsDoNotMatch")
                            )
                          );
                        },
                      }),
                    ]}
                    hasFeedback
                  >
                    <Input.Password
                      placeholder={t(
                        "tenantResources.tenants.confirmAdminPassword"
                      )}
                      autoComplete="new-password"
                      onChange={handleConfirmAdminPasswordChange}
                    />
                  </Form.Item>
                </>
              )}
            </>
          )}

          {/* Auto-Install Official Skills Switch - Only show in create mode */}
          {!editingTenant && (
            <>
              <Form.Item labelCol={{ span: 24 }} wrapperCol={{ span: 24 }}>
                <div className="flex items-center justify-between">
                  <span>
                    {t("tenantResources.tenants.installOfficialSkills")}
                  </span>
                  <Switch
                    checked={installOfficialSkills}
                    onChange={(checked) => {
                      setInstallOfficialSkills(checked);
                      if (!checked) {
                        setSelectedSkillIds(new Set<string>());
                        setInstallingSkills(new Set<string>());
                        setInstalledSkills(new Set<string>());
                      }
                    }}
                  />
                </div>
              </Form.Item>

              {/* Skill selector - show when switch is enabled */}
              {installOfficialSkills && (
                <div className="mb-4">
                  <div className="text-sm font-medium text-gray-700 mb-2">
                    {t("tenantResources.tenants.selectSkills")}
                  </div>

                  {skillsLoading ? (
                    <div className="flex items-center justify-center py-4">
                      <Spin size="small" />
                      <span className="ml-2 text-gray-500 text-sm">
                        {t("tenantResources.tenants.skillsLoading")}
                      </span>
                    </div>
                  ) : installableSkills.length === 0 ? (
                    <div className="text-gray-500 text-sm py-2">
                      {t("tenantResources.tenants.noSkillsAvailable")}
                    </div>
                  ) : (
                    <div
                      className="border border-gray-200 rounded-md max-h-60 overflow-y-auto"
                      style={{ maxHeight: "240px" }}
                    >
                      {/* Select all */}
                      <div className="flex items-center px-3 py-2 border-b border-gray-200 bg-gray-50">
                        <input
                          type="checkbox"
                          checked={installableSkills.every((s) =>
                            selectedSkillIds.has(s.name)
                          )}
                          onChange={() => {
                            if (
                              installableSkills.every((s) =>
                                selectedSkillIds.has(s.name)
                              )
                            ) {
                              setSelectedSkillIds(new Set<string>());
                            } else {
                              setSelectedSkillIds(
                                new Set(installableSkills.map((s) => s.name))
                              );
                            }
                          }}
                          className="mr-3 w-4 h-4 accent-blue-500 cursor-pointer shrink-0"
                        />
                        <span className="flex-1 text-sm font-medium text-gray-700">
                          {t("common.selectAll") || "Select all"}
                        </span>
                      </div>

                      {installableSkills.map((skill) => {
                        // Determine effective status: installing > installed > original status
                        const isInstalling = installingSkills.has(skill.name);
                        const isInstalledSession = installedSkills.has(
                          skill.name
                        );
                        const isAlreadyInstalled =
                          skill.status === "installed" || isInstalledSession;
                        const isResourceMissing =
                          skill.status === "resource_missing";

                        let iconElement: React.ReactNode;
                        let tooltipText: string;

                        if (isInstalling) {
                          iconElement = (
                            <LoaderCircle className="h-4 w-4 text-gray-400 shrink-0 animate-spin" />
                          );
                          tooltipText = t(
                            "tenantResources.tenants.skillStatus.installing"
                          );
                        } else if (isAlreadyInstalled) {
                          iconElement = (
                            <CircleCheckBig className="h-4 w-4 text-green-500 shrink-0" />
                          );
                          tooltipText = t(
                            "tenantResources.tenants.skillStatus.installed"
                          );
                        } else if (isResourceMissing) {
                          iconElement = (
                            <CircleOff className="h-4 w-4 text-red-400 shrink-0" />
                          );
                          tooltipText = t(
                            "tenantResources.tenants.skillStatus.resourceMissing"
                          );
                        } else {
                          iconElement = (
                            <CircleDot className="h-4 w-4 text-green-500 shrink-0" />
                          );
                          tooltipText = t(
                            "tenantResources.tenants.skillStatus.installable"
                          );
                        }

                        const isDisabled =
                          isAlreadyInstalled || isResourceMissing;

                        return (
                          <div
                            key={skill.skill_id}
                            className={`flex items-center px-3 py-2 border-b border-gray-100 last:border-b-0 hover:bg-gray-50 transition-colors ${
                              isDisabled ? "opacity-50" : ""
                            }`}
                          >
                            <input
                              type="checkbox"
                              checked={selectedSkillIds.has(skill.name)}
                              onChange={() => {
                                if (isInstalling) return;
                                const newSet = new Set(selectedSkillIds);
                                if (newSet.has(skill.name)) {
                                  newSet.delete(skill.name);
                                } else {
                                  newSet.add(skill.name);
                                }
                                setSelectedSkillIds(newSet);
                              }}
                              disabled={
                                isInstalling ||
                                isAlreadyInstalled ||
                                isResourceMissing
                              }
                              className="mr-3 w-4 h-4 accent-blue-500 cursor-pointer shrink-0"
                            />
                            <span className="flex-1 text-sm text-gray-800 truncate">
                              {skill.name}
                            </span>
                            <span className="ml-2 shrink-0">
                              <Tooltip title={tooltipText}>
                                {iconElement}
                              </Tooltip>
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </Form>
      </Modal>

      {/* Delete Tenant Warning Modal */}
      <Modal
        centered
        title={
          <Space className="text-red-600">
            <AlertTriangle className="h-5 w-5" />
            <span>{t("tenantResources.tenants.deleteTenant")}</span>
          </Space>
        }
        open={deleteModalVisible}
        onOk={handleDeleteConfirm}
        onCancel={handleDeleteCancel}
        okText={t("common.confirm")}
        cancelText={t("common.cancel")}
        okButtonProps={{ danger: true, disabled: deleteLoading }}
        confirmLoading={deleteConfirming}
        width={500}
      >
        <Alert
          type="error"
          showIcon
          className="mb-4"
          title={t("common.cannotBeUndone")}
          description={
            <ul className="list-disc pl-4 mt-2 space-y-1">
              <li>
                {t("tenantResources.tenants.willBeDeleted", {
                  name: deletingTenant?.tenant_name,
                })}
              </li>
              <li>{t("tenantResources.tenants.resourcesWillBeDeleted")}</li>
            </ul>
          }
        />

        {/* Users list */}
        {deleteLoading ? (
          <Spin size="small" />
        ) : tenantUsers.length > 0 ? (
          <div className="mt-4">
            <div className="font-medium text-gray-700 dark:text-gray-300 mb-2">
              {t("tenantResources.tenants.usersToBeDeleted", {
                count: tenantUsers.length,
              })}
            </div>
            <div className="max-h-32 overflow-y-auto border rounded-md">
              <table className="min-w-full text-sm">
                <thead className="bg-gray-50 dark:bg-gray-800 sticky top-0">
                  <tr>
                    <th className="px-3 py-1.5 text-left text-gray-500 dark:text-gray-400 text-xs font-normal">
                      <UserIdentityLabel emailLabelKey="tenantResources.users.email" />
                    </th>
                    <th className="px-3 py-1.5 text-left text-gray-500 dark:text-gray-400 text-xs font-normal">
                      {t("tenantResources.users.role")}
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100 dark:divide-gray-700">
                  {tenantUsers.slice(0, 5).map((user: any, idx: number) => (
                    <tr
                      key={user.id || idx}
                      className="hover:bg-gray-50 dark:hover:bg-gray-800"
                    >
                      <td className="px-3 py-1.5 text-gray-900 dark:text-gray-100 text-sm">
                        <UserIdentity
                          casUsername={user.cas_username}
                          fallback={user.username || "-"}
                        />
                      </td>
                      <td className="px-3 py-1.5 text-gray-900 dark:text-gray-100 text-sm">
                        {effectiveRoles(user)
                          .map((role) => t(roleLabelKey(role)))
                          .join(" / ") || "-"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {tenantUsers.length > 5 && (
                <div className="px-3 py-1.5 text-xs text-gray-500 bg-gray-50 dark:bg-gray-800">
                  ...and {tenantUsers.length - 5} more
                </div>
              )}
            </div>
          </div>
        ) : (
          <div className="mt-4 text-gray-500 text-sm">
            {t("tenantResources.tenants.noUsers")}
          </div>
        )}

        {/* Inline failure feedback; the modal stays open for retry */}
        {deleteError ? (
          <Alert type="error" showIcon className="mt-4" title={deleteError} />
        ) : null}
      </Modal>
    </div>
  );
}

export default function UserManageComp() {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const { user } = useAuthorizationContext();
  const { isSpeedMode, enableAidpKnowledge, enableInvitation } =
    useDeployment();
  const params = useParams();
  const locale = (params as { locale?: string })?.locale || "en";

  // Check if user is super admin (speed mode or admin role)
  const isSuperAdmin = isSpeedMode || hasRole(user, "SU");
  const readOnly = hasRole(user, "OPS") && !hasRole(user, "ADMIN", "SU");

  // Pagination state
  const [currentPage, setCurrentPage] = useState(1);

  // The active tab and a counter that the Groups tab re-reads its data on.
  const [activeTab, setActiveTab] = useState("users");
  const [groupRefreshKey, setGroupRefreshKey] = useState(0);
  const {
    data: tenantData,
    isLoading: tenantsLoading,
    refetch: refetchTenants,
  } = useTenantList({
    page: currentPage,
    page_size: DEFAULT_PAGE_SIZE,
    enabled: isSuperAdmin,
  });

  // For non-super admins, automatically select their own tenant based on user.tenantId
  // This must be declared before useQuery that uses tenantId
  const [tenantId, setTenantId] = useState<string | null>(null);
  useEffect(() => {
    if (!isSuperAdmin && user?.tenantId && !tenantId) {
      setTenantId(user.tenantId);
    }
  }, [isSuperAdmin, tenantId, user?.tenantId]);

  // For non-super-admin users, directly fetch their tenant details
  // This ensures they always get the correct tenant info regardless of pagination
  const {
    data: directTenantData,
    isLoading: directTenantLoading,
    refetch: refetchDirectTenant,
  } = useQuery({
    queryKey: ["tenant", tenantId],
    queryFn: async () => {
      if (!tenantId || isSuperAdmin) return null;
      return await getTenant(tenantId);
    },
    enabled: !!tenantId && !isSuperAdmin,
    staleTime: 1000 * 60, // Cache for 1 minute
  });

  // Handle page change
  const handlePageChange = (page: number) => {
    setCurrentPage(page);
  };

  // Reset tenants when page changes to super admin
  useEffect(() => {
    if (isSuperAdmin) {
      setCurrentPage(1);
    }
  }, [isSuperAdmin]);

  // Tenant management state for super admin operations
  const [tenantsState, setTenantsState] = useState<Tenant[]>([]);

  // User list refresh key - increment to trigger user list refetch
  const [userListRefreshKey, setUserListRefreshKey] = useState(0);

  // Invitation list refresh key - increment to trigger invitation list refetch
  const [invitationListRefreshKey, setInvitationListRefreshKey] = useState(0);

  // Get current tenant name
  // For non-super-admin: use directly fetched tenant data (directTenantData)
  // For super-admin: use paginated tenant list (tenantData)
  let currentTenant: Tenant | undefined;
  let currentTenantName = "";

  if (!isSuperAdmin && directTenantData) {
    // Non-super-admin: use directly fetched tenant info
    currentTenant = directTenantData;
    currentTenantName =
      directTenantData.tenant_name || t("tenantResources.tenants.unnamed");
  } else {
    // Super-admin: search in paginated list
    currentTenant = tenantData?.data?.find(
      (t: Tenant) => t.tenant_id === tenantId
    );
    currentTenantName =
      currentTenant?.tenant_name || t("tenantResources.tenants.unnamed");
  }
  const hasSelectedTenant = Boolean(tenantId);

  // Tenant name editing states
  const [isEditingTenantName, setIsEditingTenantName] = useState(false);
  const [editingTenantName, setEditingTenantName] = useState("");
  const tenantNameInputRef = useRef<any>(null);

  // Start editing tenant name
  const startEditingTenantName = () => {
    if (!tenantId) return;
    setEditingTenantName(currentTenantName);
    setIsEditingTenantName(true);
    // Focus input after render
    setTimeout(() => {
      tenantNameInputRef.current?.focus();
    }, 0);
  };

  // Save tenant name
  const saveTenantName = async () => {
    if (!tenantId) return;
    const trimmedName = editingTenantName.trim();
    if (!trimmedName) {
      message.error(t("tenantResources.tenants.nameRequired"));
      return;
    }
    if (trimmedName === currentTenantName) {
      setIsEditingTenantName(false);
      return;
    }
    try {
      await updateTenant(tenantId, { tenant_name: trimmedName });
      // For non-super-admin, refetch the direct tenant data; for super-admin, refetch the list
      if (!isSuperAdmin) {
        await refetchDirectTenant();
      } else {
        await refetchTenants();
      }
      message.success(t("tenantResources.tenants.updated"));
      setIsEditingTenantName(false);
    } catch (error) {
      message.error(
        getTenantResourceLimitMessage(error, t) ||
          t("tenantResources.tenantOperationFailed")
      );
    }
  };

  // Cancel editing tenant name
  const cancelEditingTenantName = () => {
    setEditingTenantName("");
    setIsEditingTenantName(false);
  };

  // Handle input key events
  const handleTenantNameKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter") {
      saveTenantName();
    } else if (e.key === "Escape") {
      cancelEditingTenantName();
    }
  };

  return (
    <div className="flex flex-col gap-6 w-full h-full px-4 py-8 sm:px-6 sm:py-10 xl:px-16">
      {/* Rendered inside the tree: a module-level <style> element is never
          mounted, so these rules must live inside the returned JSX. */}
      <style>{`
  /* antd 6 renamed the pane element: every tab panel is now an
     .ant-tabs-content child of .ant-tabs-body (there is no .ant-tabs-tabpane),
     and neither .ant-tabs-body nor the panes carry a height by default.
     .ant-tabs-body is stretched by the classNames={{ body: "h-full" }} prop;
     these rules complete the height chain so each pane fills and clips the
     tab body and the h-full/min-h-0 scroll containers inside the resource
     tabs scroll internally instead of overflowing the tab area. */
  .tenant-resource-tabs .ant-tabs-content {
    width: 100%;
    max-width: 100%;
    height: 100%;
    overflow: hidden;
  }
  .tenant-resource-tabs .ant-tabs-nav {
    flex-shrink: 0;
  }
`}</style>
      {/* Page header: grouped header without dividing line */}
      <div className="flex justify-between w-full ">
        <div className="flex items-center gap-3">
          <div className="w-12 h-12 rounded-full bg-gradient-to-br from-purple-500 to-indigo-500 flex items-center justify-center shadow-sm">
            <Building2 className="h-6 w-6 text-white" />
          </div>
          <div>
            <h1 className="text-2xl font-bold text-purple-600 dark:text-purple-500">
              {t("tenantResources.title") || "Tenant Resource Management"}
            </h1>
            <p className="text-slate-600 dark:text-slate-300 mt-1">
              {t("tenantResources.subtitle") ||
                "Manage tenants, users, groups and resources"}
            </p>
          </div>
        </div>
      </div>
      {readOnly && <Alert type="info" title={t("ops.readOnly")} showIcon />}
      <div className="flex-1 min-h-0 h-full">
        <div className="flex h-full gap-6">
          {isSuperAdmin && (
            <Can permission="tenant.list:read">
              <Col
                className="flex h-full shrink-0 flex-col"
                style={{ width: 300 }}
              >
                <div className="h-full">
                  <div className="bg-white dark:bg-gray-800 border border-gray-200 dark:border-gray-700 rounded-md shadow-sm p-3 h-full">
                    <TenantList
                      selected={tenantId}
                      onSelect={(id) => {
                        setTenantId(id);
                      }}
                      tenants={tenantData?.data || []}
                      total={tenantData?.total}
                      page={tenantData?.page}
                      pageSize={tenantData?.page_size}
                      totalPages={tenantData?.total_pages}
                      onPageChange={handlePageChange}
                      onTenantsRefetch={async () => {
                        setCurrentPage(1);
                        // Reject on refresh failure (TanStack keeps errors in
                        // the result by default) so the delete/update flows
                        // can surface the dedicated refresh-failure feedback.
                        return refetchTenants({ throwOnError: true });
                      }}
                      loading={tenantsLoading}
                      t={t}
                      onUserListRefresh={() =>
                        setUserListRefreshKey((prev) => prev + 1)
                      }
                      onInvitationListRefresh={() =>
                        setInvitationListRefreshKey((prev) => prev + 1)
                      }
                      locale={locale}
                    />
                  </div>
                </div>
              </Col>
            </Can>
          )}
          <Col className="min-w-0 min-h-0 flex-1 flex flex-col">
            <div className="bg-white dark:bg-gray-800 border border-gray-200 dark:border-gray-700 rounded-md shadow-sm h-full flex flex-col gap-4 overflow-hidden p-4 px-8">
              {hasSelectedTenant && (
                <div className="flex items-center justify-between gap-4">
                  {readOnly ? (
                    <h2 className="text-lg font-semibold">
                      {currentTenantName}
                    </h2>
                  ) : isEditingTenantName ? (
                    <Input
                      ref={tenantNameInputRef}
                      value={editingTenantName}
                      onChange={(e) => setEditingTenantName(e.target.value)}
                      onBlur={saveTenantName}
                      onKeyDown={handleTenantNameKeyDown}
                      className="text-lg font-semibold text-gray-900 dark:text-gray-100"
                      placeholder={t("tenantResources.tenants.name")}
                    />
                  ) : (
                    <div
                      className="flex items-center gap-2 group cursor-pointer"
                      onClick={startEditingTenantName}
                    >
                      <h2 className="text-lg font-semibold text-gray-900 dark:text-gray-100">
                        {currentTenantName ||
                          (directTenantLoading
                            ? t("tenantResources.tenants.loading")
                            : t("tenantResources.tenants.name"))}
                      </h2>
                      <Edit2 className="h-4 w-4 text-gray-400 opacity-0 group-hover:opacity-100 transition-opacity" />
                    </div>
                  )}
                </div>
              )}

              <div className="flex-1 min-h-0">
                <div className="flex h-full w-full">
                  {tenantId ? (
                    <Tabs
                      activeKey={activeTab}
                      // Users are added, removed and moved between groups on
                      // the Users tab. Each return to the Groups tab re-reads
                      // the tree and the member lists so they show those changes.
                      onChange={(key) => {
                        setActiveTab(key);
                        if (key === "groups")
                          setGroupRefreshKey((prev) => prev + 1);
                      }}
                      className="h-full flex flex-col tenant-resource-tabs w-full overflow-hidden"
                      classNames={{ body: "h-full" }}
                      items={[
                        {
                          key: "users",
                          label: t("tenantResources.tabs.users") || "Users",
                          children: (
                            <UserList
                              tenantId={tenantId}
                              readOnly={readOnly}
                              refreshKey={userListRefreshKey}
                            />
                          ),
                        },
                        {
                          key: "groups",
                          label: t("tenantResources.tabs.groups") || "Groups",
                          children: (
                            <GroupList
                              tenantId={tenantId}
                              readOnly={readOnly}
                              refreshKey={groupRefreshKey}
                            />
                          ),
                        },
                        {
                          key: "models",
                          label: t("tenantResources.tabs.models") || "Models",
                          children: (
                            <ModelList
                              tenantId={tenantId}
                              readOnly={readOnly}
                            />
                          ),
                        },
                        // When AIDP knowledge is enabled, the knowledge tab is managed
                        // via the unified `/knowledges` entry and must not appear here.
                        ...(!enableAidpKnowledge
                          ? [
                              {
                                key: "knowledge",
                                label:
                                  t("tenantResources.tabs.knowledge") ||
                                  "Knowledge Base",
                                children: (
                                  <KnowledgeList
                                    tenantId={tenantId}
                                    readOnly={readOnly}
                                  />
                                ),
                              },
                            ]
                          : []),
                        {
                          key: "agents",
                          label: t("tenantResources.tabs.agents") || "Agents",
                          children: (
                            <AgentList
                              tenantId={tenantId}
                              readOnly={readOnly}
                            />
                          ),
                        },
                        ...(tenantId === user?.tenantId &&
                        hasRole(user, "ADMIN", "SU")
                          ? [
                              {
                                key: "resource-configuration",
                                label: t("resourceDenylist.configurationTab"),
                                children: (
                                  <ResourceDenylistPanel
                                    key={tenantId}
                                    scope="tenant"
                                    tenantId={tenantId}
                                  />
                                ),
                              },
                            ]
                          : []),
                        ...(tenantId === user?.tenantId
                          ? [
                              {
                                key: "memory",
                                label: t("tenantResources.tabs.memory"),
                                children: (
                                  <TenantMemorySettingsTab
                                    userId={user.id}
                                    tenantId={tenantId}
                                  />
                                ),
                              },
                            ]
                          : []),
                        {
                          key: "mcp",
                          label: t("tenantResources.tabs.mcp") || "MCP",
                          className: "h-full",
                          children: (
                            <McpList tenantId={tenantId} readOnly={readOnly} />
                          ),
                        },
                        {
                          key: "skills",
                          label: "Skills",
                          children: (
                            <SkillList
                              tenantId={tenantId}
                              readOnly={readOnly}
                            />
                          ),
                        },
                        {
                          key: "tags",
                          label: t("tenantResources.tabs.tags"),
                          children: <TagList tenantId={tenantId} />,
                        },
                        ...(enableInvitation
                          ? [
                              {
                                key: "invitations",
                                label:
                                  t("tenantResources.invitation.tab") ||
                                  "Invitations",
                                children: (
                                  <InvitationList
                                    tenantId={tenantId}
                                    readOnly={readOnly}
                                    refreshKey={invitationListRefreshKey}
                                  />
                                ),
                              },
                            ]
                          : []),
                        ...(hasRole(user, "ADMIN", "SU") || readOnly
                          ? [
                              {
                                key: "apiKeys",
                                label:
                                  t("tenantResources.tabs.apiKeys") ||
                                  "API Key",
                                children: (
                                  <ApiKeyList
                                    key={tenantId}
                                    tenantId={tenantId}
                                    readOnly={
                                      readOnly || tenantId !== user?.tenantId
                                    }
                                  />
                                ),
                              },
                            ]
                          : []),
                      ]}
                    />
                  ) : (
                    <div className="flex h-full w-full flex-col items-center justify-center py-12 text-center">
                      <div className="w-16 h-16 bg-gray-100 dark:bg-gray-700 rounded-full flex items-center justify-center mb-4">
                        <Users className="h-8 w-8 text-gray-400" />
                      </div>
                      <h3 className="text-lg font-medium text-gray-900 dark:text-gray-100">
                        {t("tenantResources.selectTenantFirst") ||
                          "Please select a tenant"}
                      </h3>
                      <p className="text-gray-500 dark:text-gray-400 max-w-sm">
                        {t("tenantResources.selectTenantDescription") ||
                          "Choose a tenant from the list to manage its users, groups, models, and knowledge base."}
                      </p>
                    </div>
                  )}
                </div>
              </div>
            </div>
          </Col>
        </div>
      </div>
    </div>
  );
}
