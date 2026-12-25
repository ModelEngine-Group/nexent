// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";

import { App, Form, Modal } from "antd";

import {
  kbFieldChanged,
  validKbName,
  validKbDescription,
} from "@/ext_components/aidp/shared/utils/aidpKnowledgeValidation";
import log from "@/lib/logger";
import { hasRole } from "@/lib/roles";
import { usePermission } from "@/hooks/permission/usePermission";
import { useAidpQueryScope } from "@/ext_components/aidp/shared/hooks/useAidpQueryScope";

import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { ResourceGrantField } from "@/components/common/resource-grant/ResourceGrantField";
import {
  grantQueryKeys,
  toGrantPayload,
} from "@/services/resourceGrantService";
import type { GrantDraft } from "@/types/resourceGrant";
import type { AidpKnowledgeBaseItem } from "@/ext_components/aidp/shared/types/knowledge";
import type {
  AidpKbDetail,
  AidpUpdateKbPayload,
} from "@/ext_components/aidp/shared/types/management";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import { useSaveAidpKnowledgeSettings } from "./hooks/useAidpKnowledgeDetail";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import {
  AIDP_MODAL_STYLES,
  AidpKnowledgeBaseBasicFields,
  AidpKnowledgeBaseModalFooter,
  AidpKnowledgeBaseModalHeader,
} from "@/ext_components/aidp/shared/components/AidpKnowledgeBaseModalParts";

interface AidpUpdateKbModalProps {
  open: boolean;
  mode: "metadata" | "permissions";
  knowledgeBase: AidpKnowledgeBaseItem | null;
  onCancel: () => void;
  onSuccess: (knowledgeBase: AidpKnowledgeBaseItem, lostEdit?: boolean) => void;
}

/** The scope summary that the backend derives from the stored grants. */
const grantSummary = (draft: GrantDraft) => ({
  group_ids: draft.items.map((item) => item.group_id),
  ingroup_permission: (!draft.items.length
    ? "PRIVATE"
    : draft.items.every((item) => item.action === "edit")
      ? "EDIT"
      : "READ_ONLY") as AidpKbDetail["ingroup_permission"],
});

const AidpUpdateKbModal: React.FC<AidpUpdateKbModalProps> = ({
  open,
  mode,
  knowledgeBase,
  onCancel,
  onSuccess,
}) => {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { user, groupIds = [] } = useAuthorizationContext();
  const { can } = usePermission();
  const { key } = useAidpQueryScope();
  const { message, modal } = App.useApp();
  const tenantId = user?.tenantId || null;
  const [form] = Form.useForm();
  const [validating, setValidating] = React.useState(false);
  const saveMutation = useSaveAidpKnowledgeSettings();
  const loading = validating || saveMutation.isPending;
  const submittingRef = useRef(false);
  /** Undefined until the user confirms a grant in the dialog. */
  const [grant, setGrant] = useState<GrantDraft>();
  // A draft belongs to one opening of the modal: discard it when the modal
  // is opened again, before anything is rendered for the new opening.
  const [wasOpen, setWasOpen] = useState(open);
  if (open !== wasOpen) {
    setWasOpen(open);
    if (open) setGrant(undefined);
  }
  // A user who may edit the knowledge base may also change its grants.
  const canEdit = knowledgeBase?.permission === "EDIT";

  const nameValue = Form.useWatch("name", form);
  const descriptionValue = Form.useWatch("description", form);
  const invalidInputs =
    mode === "metadata" &&
    ((kbFieldChanged(nameValue, knowledgeBase?.kds_name) &&
      !validKbName(nameValue)) ||
      (kbFieldChanged(descriptionValue, knowledgeBase?.description ?? "") &&
        !validKbDescription(descriptionValue)));

  // Pre-fill form when opening.
  useEffect(() => {
    if (!open) return;
    if (!knowledgeBase) return;
    form.setFieldsValue({
      name: knowledgeBase.kds_name,
      description: knowledgeBase.description || "",
    });
  }, [open, knowledgeBase, form]);

  const handleOk = async () => {
    if (!knowledgeBase || !canEdit || submittingRef.current) return;
    submittingRef.current = true;
    setValidating(true);
    try {
      const values = form.getFieldsValue();

      const name =
        mode === "metadata"
          ? (values.name || "").trim()
          : knowledgeBase.kds_name.trim();
      const description =
        mode === "metadata"
          ? (values.description || "").trim()
          : (knowledgeBase.description || "").trim();
      const nameChanged =
        mode === "metadata" && kbFieldChanged(name, knowledgeBase.kds_name);
      const descriptionChanged =
        mode === "metadata" &&
        kbFieldChanged(description, knowledgeBase.description ?? "");
      const metadata = {
        ...(nameChanged ? { name } : {}),
        ...(descriptionChanged ? { description } : {}),
      };

      if (!nameChanged && !descriptionChanged && !grant) {
        form.resetFields();
        onSuccess(knowledgeBase);
        return;
      }

      // Validate only fields the user actually changed. Historical KB names
      // may not match today's naming rule; an unrelated permission edit must
      // not be blocked by re-validating the untouched name.
      const fieldsToValidate: string[] = [];
      if (mode === "metadata") {
        if (nameChanged) fieldsToValidate.push("name");
        if (descriptionChanged) fieldsToValidate.push("description");
      }
      if (fieldsToValidate.length) {
        await form.validateFields(fieldsToValidate);
      }

      // Omitted metadata fields must never trigger an upstream AIDP request.
      const id = knowledgeBase.kds_id;
      if (grant) {
        // AIDP grants are additive. Owners and full-scope users retain edit
        // access even when all group grants are removed.
        const ownGrants = grant.items.filter((item) =>
          groupIds.includes(item.group_id)
        );
        const losesEdit =
          knowledgeBase.created_by !== user?.id &&
          !hasRole(user, "SU", "ADMIN", "ASSET_OWNER") &&
          !can("aidp_kb:full_scope") &&
          !ownGrants.some((item) => item.action === "edit");
        if (losesEdit) {
          const confirmed = await modal.confirm({
            title: t("resourceGrant.knowledgeConfirmTitle"),
            content: t(
              ownGrants.length
                ? "resourceGrant.knowledgeEditWarning"
                : "resourceGrant.knowledgeRevokeWarning"
            ),
            okText: t("common.confirm"),
            cancelText: t("common.cancel"),
            okButtonProps: { danger: true },
          });
          if (!confirmed) {
            setGrant(undefined);
            return;
          }
        }
        // A confirmed grant goes through the permissions endpoint, which
        // requires one and leaves AIDP untouched when no metadata changed.
        const result = await saveMutation.mutateAsync({
          id,
          payload: { grant: toGrantPayload(grant), ...metadata },
        });
        if (!result.permissions_saved) {
          message.error(t("aidpKnowledge.updateKbFailed"));
          return;
        }
        const metadataFailed = result.metadata_status === "failed";
        if (metadataFailed) {
          message.warning(t("aidpKnowledge.updateKbMetadataFailed"));
        } else {
          message.success(t("aidpKnowledge.updateKbSuccess"));
        }
        const updated = result.metadata;
        form.resetFields();
        const grantKey = grantQueryKeys.resource("aidp_kb", id);
        if (losesEdit) {
          // Removing an observed query would fetch it again before navigation.
          const detailKey = [...key, "detail", id];
          void queryClient.cancelQueries({ queryKey: detailKey });
          void queryClient.invalidateQueries({
            queryKey: detailKey,
            refetchType: "none",
          });
          void queryClient.invalidateQueries({ queryKey: [...key, "list"] });
        }
        void queryClient.invalidateQueries({
          queryKey: grantKey,
          refetchType: losesEdit ? "none" : "active",
        });
        void queryClient.invalidateQueries({
          queryKey: ["grants-by-group", tenantId],
        });
        onSuccess(
          {
            ...knowledgeBase,
            kds_name:
              !metadataFailed && nameChanged
                ? updated?.kds_name || name
                : knowledgeBase.kds_name,
            description:
              !metadataFailed && descriptionChanged
                ? (updated?.description ?? description)
                : knowledgeBase.description,
            ...grantSummary(grant),
            resource_status:
              result.metadata_status === "updated"
                ? "ACTIVE"
                : knowledgeBase.resource_status,
          },
          losesEdit
        );
      } else {
        // A metadata-only edit uses the knowledge base update, which does not
        // accept a body that holds only a grant.
        const payload: AidpUpdateKbPayload = metadata;
        const updated = await aidpKnowledgeService.updateKb(id, payload);
        message.success(t("aidpKnowledge.updateKbSuccess"));
        form.resetFields();
        onSuccess({
          ...knowledgeBase,
          ...(nameChanged ? { kds_name: updated.kds_name || name } : {}),
          ...(descriptionChanged
            ? { description: updated.description ?? description }
            : {}),
          resource_status: "ACTIVE",
        });
      }
    } catch (error) {
      if (error && typeof error === "object" && "errorFields" in error) {
        return;
      }
      log.error("Failed to update AIDP knowledge base:", {
        id: knowledgeBase.kds_id,
        error,
      });
      message.error(
        getAidpErrorMessage(error, t, t("aidpKnowledge.updateKbFailed"))
      );
    } finally {
      submittingRef.current = false;
      setValidating(false);
    }
  };

  const handleCancel = () => {
    if (submittingRef.current) return;
    form.resetFields();
    onCancel();
  };

  return (
    <Modal
      open={open}
      title={null}
      onOk={handleOk}
      onCancel={handleCancel}
      okText={t("common.confirm")}
      cancelText={t("common.cancel")}
      confirmLoading={loading}
      closable={!loading}
      keyboard={!loading}
      centered
      width={640}
      mask={{ closable: false }}
      destroyOnHidden
      styles={AIDP_MODAL_STYLES}
      footer={
        <AidpKnowledgeBaseModalFooter
          onCancel={handleCancel}
          onSubmit={handleOk}
          loading={loading}
          submitDisabled={!canEdit || invalidInputs}
          cancelText={t("common.cancel")}
          submitText={t("common.confirm")}
        />
      }
    >
      <div>
        <AidpKnowledgeBaseModalHeader
          title={
            mode === "metadata"
              ? t("aidpKnowledge.updateKb")
              : t("aidpKnowledge.detailPermissions")
          }
          subtitle={
            mode === "metadata" ? t("knowledgeBase.create.subtitle") : undefined
          }
        />
        <Form
          form={form}
          layout="vertical"
          style={{ padding: "20px 24px 8px" }}
        >
          {mode === "metadata" && (
            <AidpKnowledgeBaseBasicFields
              t={t}
              originalName={knowledgeBase?.kds_name}
              originalDescription={knowledgeBase?.description ?? ""}
            />
          )}
          {knowledgeBase && (
            <ResourceGrantField
              key={knowledgeBase.kds_id}
              resourceType="aidp_kb"
              resourceId={knowledgeBase.kds_id}
              tenantId={tenantId}
              value={grant}
              onChange={canEdit ? setGrant : undefined}
              help={t("resourceGrant.aidpKnowledgeHelp")}
            />
          )}
        </Form>
      </div>
    </Modal>
  );
};

export default AidpUpdateKbModal;
