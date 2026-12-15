// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useState } from "react";
import { Modal, Button, Table } from "antd";
import { Maximize, Minimize } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import { McpTool } from "@/types/agentConfig";
import { InlineTextEdit } from "@/components/common/InlineTextEdit";
import { getToolDisplayText, getToolDisplayLocale } from "@/lib/utils";
import { updateToolDisplayText } from "@/services/agentConfigService";

interface McpToolListModalProps {
  open: boolean;
  onCancel: () => void;
  loading: boolean;
  tools: McpTool[];
  serverName: string;
  zIndex?: number;
}

export default function McpToolListModal({
  open,
  onCancel,
  loading,
  tools,
  serverName,
  zIndex,
}: McpToolListModalProps) {
  const { t } = useTranslation("common");
  const queryClient = useQueryClient();
  const [expandedDescriptions, setExpandedDescriptions] = useState<Set<string>>(new Set());
  const [rows, setRows] = useState<McpTool[]>(tools);

  useEffect(() => {
    setRows(tools);
  }, [tools]);

  const saveDisplayText = async (
    record: McpTool,
    field: "display_name" | "display_description",
    value: string
  ) => {
    if (!record.tool_id) {
      throw new Error(t("toolDisplayText.refreshRequired"));
    }
    const locale = getToolDisplayLocale();
    const current = record.display_text?.[locale] ?? {};
    const result = await updateToolDisplayText({
      tool_id: record.tool_id,
      locale,
      display_name:
        field === "display_name" ? value : current.display_name ?? null,
      display_description:
        field === "display_description"
          ? value
          : current.display_description ?? null,
    });
    if (!result.success) {
      throw new Error(result.message);
    }
    setRows((prev) =>
      prev.map((row) =>
        row.name === record.name
          ? { ...row, display_text: result.data ?? row.display_text }
          : row
      )
    );
    void queryClient.invalidateQueries({ queryKey: ["tools"] });
  };

  const toggleDescription = (toolName: string) => {
    const newExpanded = new Set(expandedDescriptions);
    if (newExpanded.has(toolName)) {
      newExpanded.delete(toolName);
    } else {
      newExpanded.add(toolName);
    }
    setExpandedDescriptions(newExpanded);
  };

  const toolColumns = [
    {
      title: t("mcpConfig.toolsList.column.name"),
      dataIndex: "name",
      key: "name",
      width: "30%",
      render: (_: string, record: McpTool) => (
        <InlineTextEdit
          value={getToolDisplayText(record).name}
          editable={record.display_text_editable === true}
          disabled={!record.tool_id}
          disabledReason={t("toolDisplayText.refreshRequired")}
          maxLength={100}
          ariaLabel={t("mcpConfig.toolsList.column.name")}
          onSave={(value) => saveDisplayText(record, "display_name", value)}
        />
      ),
    },
    {
      title: t("mcpConfig.toolsList.column.description"),
      dataIndex: "description",
      key: "description",
      width: "70%",
      render: (text: string, record: McpTool) => {
        const displayDescription = getToolDisplayText(record).description;
        if (record.display_text_editable === true) {
          return (
            <InlineTextEdit
              value={displayDescription}
              editable
              disabled={!record.tool_id}
              disabledReason={t("toolDisplayText.refreshRequired")}
              maxLength={500}
              multiline
              collapseLength={100}
              ariaLabel={t("mcpConfig.toolsList.column.description")}
              onSave={(value) =>
                saveDisplayText(record, "display_description", value)
              }
            />
          );
        }
        const isExpanded = expandedDescriptions.has(record.name);
        const maxLength = 100;
        const needsExpansion =
          displayDescription && displayDescription.length > maxLength;
        return (
          <div>
            <div style={{ marginBottom: needsExpansion ? 8 : 0 }}>
              {needsExpansion && !isExpanded
                ? `${displayDescription.substring(0, maxLength)}...`
                : displayDescription}
            </div>
            {needsExpansion && (
              <Button
                type="link"
                size="small"
                icon={isExpanded ? <Minimize size={16} /> : <Maximize size={16} />}
                onClick={() => toggleDescription(record.name)}
                style={{ padding: 0, height: "auto" }}
              >
                {isExpanded ? t("mcpConfig.toolsList.button.collapse") : t("mcpConfig.toolsList.button.expand")}
              </Button>
            )}
          </div>
        );
      },
    },
  ];

  return (
    <Modal
      title={`${serverName} - ${t("mcpConfig.toolsList.title")}`}
      open={open}
      onCancel={onCancel}
      width={800}
      zIndex={zIndex}
      footer={[<Button key="close" onClick={onCancel}>{t("mcpConfig.modal.close")}</Button>]}
    >
      <Table
        loading={{ spinning: loading, description: t("mcpConfig.toolsList.loading") }}
        columns={toolColumns}
        dataSource={rows}
        rowKey="name"
        size="small"
        pagination={false}
        locale={{ emptyText: t("mcpConfig.toolsList.empty") }}
        scroll={{ y: 500 }}
      />
    </Modal>
  );
}
