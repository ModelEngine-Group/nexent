// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { ResourceGrantAction } from "./ResourceGrantAction";

import React, { useState } from "react";
import { useTranslation } from "react-i18next";
import { Table, Button, message, Tag, Tooltip } from "antd";
import {
  CheckCircle,
  CircleEllipsis,
  CircleHelp,
  CircleSlash,
  Edit,
  RefreshCw,
  Trash2,
  TriangleAlert,
  XCircle,
} from "lucide-react";
import { ColumnsType } from "antd/es/table";
import type { TablePaginationConfig } from "antd";
import { FilterValue, SorterResult } from "antd/es/table/interface";
import { useManageTenantModels } from "@/hooks/model/useManageTenantModels";
import { useCapacityCoverage } from "@/hooks/model/useCapacityCoverage";
import { modelService } from "@/services/modelService";
import { type ModelOption, type ModelType } from "@/types/modelConfig";
import { MODEL_TYPES } from "@/const/modelConfig";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { useTablePageSize } from "@/hooks/useTablePageSize";
import {
  DEFAULT_PAGE_SIZE,
  PAGE_SIZE_OPTIONS,
  PAGE_SIZE_SELECT_PROPS,
} from "@/lib/pagination";
import { ModelAddDialog } from "../../../models/components/model/ModelAddDialog";
import { ModelEditDialog } from "../../../models/components/model/ModelEditDialog";
import ModelCapacityCoverageWidget from "./ModelCapacityCoverageWidget";

export default function ModelList({
  tenantId,
  readOnly = false,
}: {
  tenantId: string | null;
  readOnly?: boolean;
}) {
  const { t } = useTranslation("common");
  const { confirm } = useConfirmModal();
  const { hasPermission } = useAuthorizationContext();
  const canCreate = !readOnly && hasPermission("model:create");
  const canEdit = !readOnly && hasPermission("model:edit");
  const canDelete = !readOnly && hasPermission("model:delete");

  const { bareModelIds } = useCapacityCoverage();

  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useTablePageSize("resource-manage.models");

  const {
    models = [],
    total = 0,
    isLoading,
    refetch,
  } = useManageTenantModels({
    tenantId: tenantId || "",
    page,
    pageSize,
  });

  const [editingModel, setEditingModel] = useState<ModelOption | null>(null);
  const [addDialogVisible, setAddDialogVisible] = useState(false);

  const [checkingConnectivity, setCheckingConnectivity] = useState<Set<string>>(
    new Set()
  );

  const openCreate = () => {
    setAddDialogVisible(true);
  };

  const handleAddDialogClose = () => {
    setAddDialogVisible(false);
  };

  const handleAddDialogSuccess = async () => {
    await refetch();
    setAddDialogVisible(false);
  };

  const handleEditDialogClose = () => {
    setEditingModel(null);
  };

  const handleEditDialogSuccess = async () => {
    await refetch();
    setEditingModel(null);
  };

  const openEdit = (model: ModelOption) => {
    setEditingModel(model);
  };

  const handleDelete = async (displayName: string, _provider?: string) => {
    if (!tenantId) {
      message.error(t("tenantResources.tenants.tenantIdRequired"));
      return;
    }
    try {
      await modelService.deleteManageTenantModel({
        tenantId,
        displayName,
      });
      message.success(t("tenantResources.models.deleteSuccess"));
      refetch();
    } catch (error: any) {
      if (error.response?.data?.message) {
        message.error(error.response.data.message);
      } else {
        message.error(t("tenantResources.models.deleteFailed"));
      }
    }
  };

  // Handle checking model connectivity
  const handleCheckConnectivity = async (
    displayName: string,
    modelType: string
  ) => {
    if (!tenantId) {
      message.error(t("tenantResources.tenants.tenantIdRequired"));
      return;
    }

    setCheckingConnectivity((prev) => new Set(prev).add(displayName));
    try {
      const isConnected = await modelService.checkManageTenantModelConnectivity(
        tenantId,
        displayName,
        modelType
      );
      if (isConnected) {
        message.success(t("tenantResources.models.connectivitySuccess"));
      } else {
        message.error(t("tenantResources.models.connectivityFailed"));
      }
      refetch();
    } catch (error) {
      message.error(t("tenantResources.models.connectivityError"));
    } finally {
      setCheckingConnectivity((prev) => {
        const next = new Set(prev);
        next.delete(displayName);
        return next;
      });
    }
  };

  const handlePageChange = (
    pagination: TablePaginationConfig,
    _filters: Record<string, FilterValue | null>,
    _sorter: SorterResult<ModelOption> | SorterResult<ModelOption>[]
  ) => {
    const newPage = pagination.current || 1;
    const newPageSize = pagination.pageSize || DEFAULT_PAGE_SIZE;
    if (newPageSize !== pageSize) {
      // A new page size restarts from page 1 so the table never parks on a
      // page that no longer exists.
      setPageSize(newPageSize);
      setPage(1);
    } else {
      setPage(newPage);
    }
  };

  const getModelTypeName = (type: ModelType) => {
    switch (type) {
      case MODEL_TYPES.LLM:
        return t("model.type.llm");
      case MODEL_TYPES.EMBEDDING:
        return t("model.type.embedding");
      case MODEL_TYPES.MULTI_EMBEDDING:
        return t("model.type.multiEmbedding");
      case MODEL_TYPES.RERANK:
        return t("model.type.rerank");
      case MODEL_TYPES.STT:
        return t("model.type.stt");
      case MODEL_TYPES.TTS:
        return t("model.type.tts");
      case MODEL_TYPES.VLM:
        return t("model.type.imageUnderstanding");
      case MODEL_TYPES.VLM2:
        return t("model.type.imageGeneration");
      case MODEL_TYPES.VLM3:
        return t("model.type.videoUnderstanding");
      case MODEL_TYPES.VLM4: {
        return t("model.type.audioUnderstanding");
      }
      default:
        return t("model.type.unknown");
    }
  };

  const columns: ColumnsType<ModelOption> = [
    {
      title: t("resourceGrant.scope"),
      key: "grantScope",
      width: 160,
      ellipsis: true,
      render: (_, model) => model.grantScope === "all"
        ? t("resourceGrant.tenantPublic")
        : model.grantScope === "groups"
          ? model.grantGroupNames?.join(t("resourceGrant.separator")) || t("resourceGrant.modelNoGroups")
          : "—",
    },
    {
      title: t("common.name"),
      dataIndex: "displayName",
      key: "displayName",
      width: 180,
      ellipsis: true,
      render: (displayName: string, record: ModelOption) => {
        // bareModelIds comes from /capacity-coverage which already filters
        // by CAPACITY_COVERAGE_MODEL_TYPES on the backend (llm/vlm/vlm2/vlm3).
        // The earlier `type === 'llm' || 'vlm'` guard was a duplicated
        // type list that drifted -- it silently hid the badge on vlm2
        // (image-gen) and vlm3 (video-und) rows even when backend marked
        // them bare. Drop the guard and trust the authoritative set.
        const isBareCapacity = Boolean(
          record.id && bareModelIds.has(record.id)
        );

        return (
          <div className="flex items-center">
            <span className="truncate">{displayName}</span>
            {isBareCapacity && (
              <Tooltip title={t("model.list.capacityWarning.badgeTooltip")}>
                <TriangleAlert
                  size={14}
                  className="text-yellow-500 cursor-pointer ml-1.5 shrink-0"
                  onClick={(e) => {
                    e.stopPropagation();
                    if (canEdit) openEdit(record);
                  }}
                />
              </Tooltip>
            )}
          </div>
        );
      },
    },
    {
      title: t("common.type"),
      dataIndex: "type",
      key: "type",
      width: 220,
      ellipsis: {
        showTitle: false,
      },
      render: (type: ModelType) => {
        const typeName = getModelTypeName(type);
        return (
          <Tooltip title={typeName} placement="topLeft">
            <Tag
              color="default"
              className="max-w-full"
              style={{ display: "inline-flex", verticalAlign: "middle" }}
            >
              <span className="truncate">{typeName}</span>
            </Tag>
          </Tooltip>
        );
      },
    },
    {
      title: t("common.status"),
      dataIndex: "connect_status",
      key: "connect_status",
      width: 120,
      render: (status: string) => {
        const color =
          status === "available"
            ? "#229954"
            : status === "unavailable"
              ? "#E74C3C"
              : status === "detecting"
                ? "#5499C7"
                : status === "not_detected"
                  ? "#AEB6BF"
                  : "#2E4053";

        const icon =
          status === "available" ? (
            <CheckCircle className="w-3 h-3" />
          ) : status === "unavailable" ? (
            <CircleSlash className="w-3 h-3" />
          ) : status === "detecting" ? (
            <CircleEllipsis className="w-3 h-3" />
          ) : status === "not_detected" ? (
            <CircleHelp className="w-3.5 h-3.5" />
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
            {t(`tenantResources.models.status.${status}`)}
          </Tag>
        );
      },
    },
    {
      title: t("common.source"),
      dataIndex: "source",
      key: "source",
      width: 180,
      ellipsis: {
        showTitle: false,
      },
      render: (source: string) => (
        <Tooltip title={source} placement="topLeft">
          <Tag
            color="default"
            className="max-w-full"
            style={{ display: "inline-flex", verticalAlign: "middle" }}
          >
            <span className="truncate">{source}</span>
          </Tag>
        </Tooltip>
      ),
    },
    {
      title: t("common.actions"),
      key: "actions",
      width: 210,
      render: (_, record: ModelOption) => (
        <div className="flex items-center space-x-2">
          <Tooltip title={t("tenantResources.models.checkConnectivity")}>
            <Button
              type="text"
              icon={
                checkingConnectivity.has(record.displayName) ? (
                  <RefreshCw className="h-4 w-4 animate-spin" />
                ) : (
                  <RefreshCw className="h-4 w-4" />
                )
              }
              onClick={() =>
                handleCheckConnectivity(record.displayName, record.type)
              }
              size="small"
              loading={checkingConnectivity.has(record.displayName)}
            />
          </Tooltip>
          {canEdit && (
            <Tooltip title={t("tenantResources.models.editModel")}>
              <Button
                type="text"
                icon={<Edit className="h-4 w-4" />}
                onClick={() => openEdit(record)}
                size="small"
              />
            </Tooltip>
          )}
          {canEdit && tenantId && record.id != null && (
            <ResourceGrantAction
              tenantId={tenantId}
              resourceType="model"
              resourceId={String(record.id)}
              name={record.displayName}
              onSave={(grant) => modelService.updateManageTenantModel({
                tenantId,
                currentDisplayName: record.displayName,
                grant,
              })}
              onSaved={refetch}
            />
          )}
          {canDelete && (
            <Tooltip title={t("tenantResources.models.deleteModel")}>
              <Button
                type="text"
                danger
                icon={<Trash2 className="h-4 w-4" />}
                size="small"
                onClick={() =>
                  confirm({
                    title: t("tenantResources.models.confirmDelete"),
                    content: t("common.cannotBeUndone"),
                    okText: t("common.confirm"),
                    cancelText: t("common.cancel"),
                    onOk: () => handleDelete(record.displayName, record.source),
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
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <div className="mb-4 flex shrink-0 flex-col gap-4 [&>.ant-card]:!mb-0">
        <ModelCapacityCoverageWidget />
        {canCreate && (
          <div className="flex shrink-0 flex-wrap items-center justify-end gap-3">
            <Button type="primary" onClick={openCreate}>
              + {t("modelConfig.button.addCustomModel")}
            </Button>
          </div>
        )}
      </div>

      <Table
        columns={columns}
        dataSource={models}
        loading={isLoading}
        rowKey="id"
        pagination={{
          current: page,
          pageSize: pageSize,
          total: total,
          showSizeChanger: PAGE_SIZE_SELECT_PROPS,
          pageSizeOptions: PAGE_SIZE_OPTIONS,
        }}
        onChange={handlePageChange}
        scroll={{ y: "calc(100vh - 580px)" }}
        className="min-h-0 flex-1 [&_.ant-table]:h-full [&_.ant-table-thead>tr>th]:whitespace-nowrap"
      />

      <ModelAddDialog
        isOpen={addDialogVisible}
        onClose={handleAddDialogClose}
        onSuccess={handleAddDialogSuccess}
        tenantId={tenantId || undefined}
      />

      <ModelEditDialog
        model={editingModel}
        tenantId={tenantId || undefined}
        onClose={handleEditDialogClose}
        onSuccess={handleEditDialogSuccess}
      />
    </div>
  );
}
