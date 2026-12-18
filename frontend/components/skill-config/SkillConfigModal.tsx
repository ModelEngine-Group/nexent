// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useState, useEffect, useMemo, useCallback } from "react";
import { useTranslation } from "react-i18next";
import { Select, Input, InputNumber, message, Tag, Skeleton } from "antd";
import { CloseOutlined } from "@ant-design/icons";

import { Skill, SkillParam } from "@/types/agentConfig";
import { KnowledgeBase } from "@/types/knowledgeBase";
import KnowledgeSelectorDrawer from "@/components/tool-config/KnowledgeSelectorDrawer";
import {
  getToolTypeForSkill,
  skillRequiresKbSelection as checkSkillRequiresKb,
  ToolKbType,
} from "@/components/tool-config";
import { useIdataSpaces, useKnowledgeBasesForToolConfig } from "@/hooks/useKnowledgeBaseSelector";
import {
  ParamDialog,
  ParamField,
  ParamInput,
  ParamSwitch,
} from "@/components/resource-picker/ParamDialog";
import log from "@/lib/logger";
import {
  knowledgeScopeParam,
  KNOWLEDGE_SCOPE_FIELDS,
} from "@/lib/managedKnowledgeTools";
import {
  isZhLocale,
  getKbDisplayName,
  mapKbIdsToDisplayNames,
  parseKbIds,
} from "@/lib/utils";

export interface SkillConfigModalProps {
  isOpen: boolean;
  onCancel: () => void;
  onSave?: (params: SkillParam[]) => void | Promise<void>;
  skill: Skill;
  initialParams: SkillParam[];
  currentAgentId?: number;
  zIndex?: number;
  maskClosable?: boolean;
}

const officialSearchSkills = new Set([
  "search-knowledge-base",
  "search-datamate",
  "search-dify",
  "search-idata",
]);

function extractDefaultValue(value: any, type: string): any {
  if (value !== undefined && value !== null) return value;
  switch (type) {
    case "string":
    case "Optional":
      return "";
    case "number":
      return undefined;
    case "boolean":
      return false;
    case "array":
      return [];
    case "object":
      return {};
    default:
      return undefined;
  }
}

export default function SkillConfigModal({
  isOpen,
  onCancel,
  onSave,
  skill,
  initialParams,
  currentAgentId,
  zIndex,
  maskClosable = true,
}: SkillConfigModalProps) {
  const [currentParams, setCurrentParams] = useState<SkillParam[]>([]);
  const { t } = useTranslation("common");
  const isZh = isZhLocale();

  // Recognize historical knowledge parameters until the official pack is refreshed.
  const skillRequiresKbSelection = useMemo(() => {
    return checkSkillRequiresKb(initialParams || []);
  }, [initialParams]);

  const toolName = skill?.tool_name ?? initialParams?.[0]?.bindingToolName;
  const skillToolType = useMemo<ToolKbType>(() => {
    return getToolTypeForSkill(skill?.name.replace(/_\d+$/, "") || "", toolName);
  }, [skill?.name, toolName]);

  const scopeParam = knowledgeScopeParam(initialParams || []);
  const canonicalScope = officialSearchSkills.has(
    skill.name.replace(/_\d+$/, "")
  );
  const kbParamName =
    canonicalScope && scopeParam ? "index_names" : scopeParam?.name;

  // Compute the set of param indices that should be visible, based on depends_on.
  // A param is hidden when its dependency's current value is falsy.
  const visibleIndices = useMemo<Set<number>>(() => {
    const hidden = new Set<number>();
    currentParams.forEach((param, idx) => {
      if (param.depends_on) {
        const depIdx = currentParams.findIndex(
          (p) => p.name === param.depends_on
        );
        if (depIdx !== -1) {
          const depVal = currentParams[depIdx].value;
          if (!depVal) {
            hidden.add(idx);
          }
        }
      }
    });
    return new Set(
      currentParams.map((_, i) => i).filter((i) => !hidden.has(i))
    );
  }, [currentParams]);

  // Knowledge base selector state
  const [kbSelectorVisible, setKbSelectorVisible] = useState(false);
  const [kbConnection, setKbConnection] = useState<{
    serverUrl?: string;
    apiKey?: string;
    userId?: string;
    knowledgeSpaceId?: string;
    saved?: { agentId: number; toolId: number };
  }>();
  const [currentKbParamIndex, setCurrentKbParamIndex] = useState<number | null>(
    null
  );
  const [selectedKbIds, setSelectedKbIds] = useState<string[]>([]);
  const [selectedKbDisplayNames, setSelectedKbDisplayNames] = useState<
    string[]
  >([]);
  const [hasSubmitted, setHasSubmitted] = useState(false);
  const [saving, setSaving] = useState(false);

  const { data: knowledgeBases = [], isFetching: kbLoading, refetch: refreshKnowledgeBases } =
    useKnowledgeBasesForToolConfig(
      isOpen && skillRequiresKbSelection && kbSelectorVisible ? skillToolType : null,
      kbConnection
    );

  // Sync selectedKbDisplayNames when knowledgeBases or selectedKbIds changes
  useEffect(() => {
    if (selectedKbIds.length > 0 && knowledgeBases.length > 0) {
      setSelectedKbDisplayNames(
        mapKbIdsToDisplayNames(selectedKbIds, knowledgeBases)
      );
    }
  }, [knowledgeBases, selectedKbIds]);

  // Reset state when modal opens
  useEffect(() => {
    if (isOpen) {
      setSelectedKbIds([]);
      setSelectedKbDisplayNames([]);
      setHasSubmitted(false);
      setKbSelectorVisible(false);
      setCurrentKbParamIndex(null);
      setKbConnection(undefined);
    }
  }, [isOpen]);

  useEffect(() => {
    if (selectedKbIds.length > 0 && knowledgeBases.length > 0) {
      const validKbIds = selectedKbIds.filter((id) =>
        knowledgeBases.some((kb) => String(kb.id).trim() === String(id).trim())
      );
      if (validKbIds.length !== selectedKbIds.length) {
        setSelectedKbIds(validKbIds);
        setSelectedKbDisplayNames(
          mapKbIdsToDisplayNames(validKbIds, knowledgeBases)
        );
      }
    }
  }, [knowledgeBases, selectedKbIds]);

  // Build currentParams: merge saved config_values with schema defaults.
  // config_values from the database (skill.config_values) takes precedence over schema defaults.
  useEffect(() => {
    if (!isOpen) return;

    const schema =
      initialParams && Array.isArray(initialParams) ? initialParams : [];

    // Saved config_values from database (per-agent instance values)
    const savedConfigValues =
      skill.config_values && typeof skill.config_values === "object"
        ? skill.config_values
        : {};

    const merged: SkillParam[] = schema.flatMap((param) => {
      if (canonicalScope && KNOWLEDGE_SCOPE_FIELDS.has(param.name)) {
        if (param !== scopeParam) return [];
        const savedScope =
          savedConfigValues.index_names ??
          savedConfigValues[param.name] ??
          savedConfigValues.dataset_ids ??
          savedConfigValues.kds_list;
        return [
          {
            ...param,
            name: "index_names",
            type: "array",
            value: parseKbIds(savedScope ?? param.value),
          },
        ];
      }
      return [{
        ...param,
        value:
          savedConfigValues[param.name] !== undefined
            ? savedConfigValues[param.name]
            : skill.config_source === "tool"
              ? param.value
              : extractDefaultValue(param.value, param.type),
      }];
    });

    setCurrentParams(merged);

    // Parse initial knowledge base IDs from the relevant param (index_names or dataset_ids)
    if (skillRequiresKbSelection && kbParamName) {
      const kbParam = merged.find((p) => p.name === kbParamName);
      if (kbParam?.value) {
        const ids = parseKbIds(kbParam.value);
        if (ids.length > 0) {
          setSelectedKbIds(ids);
        }
      }
    }
  }, [
    isOpen,
    initialParams,
    skill.config_values,
    skill.config_source,
    skillRequiresKbSelection,
    kbParamName,
    scopeParam,
    canonicalScope,
  ]);

  const updateParamValue = useCallback((index: number, value: unknown) => {
    setCurrentParams((prev) => {
      const next = [...prev];
      if (next[index]) next[index] = { ...next[index], value };
      return next;
    });
  }, []);

  const getLocalizedDescription = useCallback(
    (param: SkillParam) => {
      return isZh
        ? param.description_zh || param.description_en
        : param.description_en;
    },
    [isZh]
  );

  const textParam = (name: string) => {
    const value = currentParams.find((param) => param.name === name)?.value;
    return typeof value === "string" ? value.trim() : "";
  };
  const keyField = currentParams.find((param) => param.name === "api_key");
  const bindingToolId = skill.tool_id ?? keyField?.bindingToolId;
  const serverUrl = textParam("server_url");
  const apiKey = textParam("api_key");
  const userId = textParam("user_id");
  const saved = currentAgentId && bindingToolId && keyField?.configured && !apiKey
    ? { agentId: currentAgentId, toolId: bindingToolId }
    : undefined;
  const { data: spaces = [], isFetching: loadingSpaces } = useIdataSpaces(
    isOpen && skillToolType === "idata_search", serverUrl, userId, apiKey, saved
  );

  const openKbSelector = (paramIndex: number) => {
    setKbConnection({
      serverUrl, apiKey, userId, saved,
      knowledgeSpaceId: textParam("knowledge_space_id"),
    });
    setCurrentKbParamIndex(paramIndex);
    setKbSelectorVisible(true);
  };

  // Handle knowledge base selection confirm
  const handleKbConfirm = (selectedKnowledgeBases: KnowledgeBase[]) => {
    const ids = selectedKnowledgeBases.map((kb) => kb.id);
    const displayNames = selectedKnowledgeBases.map((kb) =>
      getKbDisplayName(kb)
    );

    setSelectedKbIds(ids);
    setSelectedKbDisplayNames(displayNames);
    setHasSubmitted(false);

    if (currentKbParamIndex !== null) {
      updateParamValue(currentKbParamIndex, ids);
    }

    setKbSelectorVisible(false);
    setCurrentKbParamIndex(null);
  };

  // Remove a single knowledge base from selection
  const removeKbFromSelection = (indexToRemove: number, paramIndex: number) => {
    const newIds = selectedKbIds.filter((_, i) => i !== indexToRemove);
    const newDisplayNames = selectedKbDisplayNames.filter(
      (_, i) => i !== indexToRemove
    );

    setSelectedKbIds(newIds);
    setSelectedKbDisplayNames(newDisplayNames);
    setHasSubmitted(false);

    updateParamValue(paramIndex, newIds);
  };

  // Render knowledge base selector input (clickable input that opens selector modal)
  const renderKbSelectorInput = useCallback(
    (param: SkillParam, index: number) => {
      let displayNames = selectedKbDisplayNames;
      let ids = selectedKbIds;
      if (
        displayNames.length === 0 &&
        ids.length > 0 &&
        knowledgeBases.length > 0
      ) {
        displayNames = mapKbIdsToDisplayNames(ids, knowledgeBases);
      }

      const placeholder = t(
        "toolConfig.input.knowledgeBaseSelector.placeholder",
        {
          name: getLocalizedDescription(param) || param.name,
        }
      );

      const hasError =
        hasSubmitted && param.required && selectedKbIds.length === 0;

      return (
        <div>
          <div
            className={`flex min-h-7 w-full cursor-pointer flex-wrap items-center gap-1 rounded-[2px] border bg-white px-3 transition-colors ${
              hasError
                ? "border-red-500 hover:border-red-500"
                : "border-[#D9D9D9] hover:border-[#2673E5]"
            }`}
            onClick={() => openKbSelector(index)}
            title={displayNames.join(", ")}
          >
            {kbLoading && knowledgeBases.length === 0 ? (
              <div className="flex w-full items-center gap-2">
                <Skeleton.Input active size="small" style={{ width: "60%" }} />
              </div>
            ) : displayNames.length > 0 ? (
              displayNames.map((name, i) => (
                <Tag
                  key={ids[i]}
                  closable
                  closeIcon={
                    <span className="ant-tag-close-icon">
                      <CloseOutlined style={{ fontSize: "10px" }} />
                    </span>
                  }
                  onClose={(e) => {
                    e.stopPropagation();
                    removeKbFromSelection(i, index);
                  }}
                  style={{ marginRight: 0 }}
                >
                  <span
                    style={{
                      maxWidth: "150px",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                    title={name}
                  >
                    {name}
                  </span>
                </Tag>
              ))
            ) : (
              <span style={{ color: "#999", fontSize: "14px" }}>
                {placeholder}
              </span>
            )}
          </div>
          {hasError && (
            <div
              style={{ color: "#ff4d4f", fontSize: "12px", marginTop: "4px" }}
            >
              {t("toolConfig.validation.selectKb")}
            </div>
          )}
        </div>
      );
    },
    [
      selectedKbIds,
      selectedKbDisplayNames,
      hasSubmitted,
      kbLoading,
      knowledgeBases,
      openKbSelector,
      removeKbFromSelection,
      getLocalizedDescription,
      t,
    ]
  );

  const renderParamInput = (param: SkillParam, index: number) => {
    // For knowledge base selector, use custom input
    if (skillRequiresKbSelection && param.name === kbParamName) {
      return renderKbSelectorInput(param, index);
    }

    const placeholder = getLocalizedDescription(param) || param.name;

    if (skillToolType === "idata_search" && param.name === "knowledge_space_id") {
      return (
        <Select
          showSearch
          optionFilterProp="label"
          className="w-full"
          value={param.value || undefined}
          placeholder={placeholder}
          loading={loadingSpaces}
          options={spaces.map((space) => ({ value: space.id, label: space.name }))}
          onChange={(value) => {
            updateParamValue(index, value);
            setSelectedKbIds([]);
            setSelectedKbDisplayNames([]);
            setKbConnection(undefined);
          }}
        />
      );
    }

    if (param.sensitive) {
      return (
        <Input.Password
          value={param.value == null ? "" : String(param.value)}
          onChange={(e) => updateParamValue(index, e.target.value)}
          placeholder={param.configured ? "••••••••" : placeholder}
          autoComplete="new-password"
        />
      );
    }
    switch (param.type) {
      case "number":
        return (
          <InputNumber
            className="!w-full !rounded-[2px] !border-[#D9D9D9]"
            controls={false}
            value={param.value}
            onChange={(value) => updateParamValue(index, value)}
            placeholder={placeholder}
          />
        );

      case "array":
      case "object":
        return (
          <Input.TextArea
            className="!rounded-[2px] !border-[#D9D9D9] !text-[14px]"
            value={param.value != null ? String(param.value) : ""}
            onChange={(e) => updateParamValue(index, e.target.value)}
            placeholder={placeholder}
            autoSize={{ minRows: 1, maxRows: 6 }}
          />
        );

      case "string":
      case "Optional":
      default:
        return (
          <ParamInput
            value={param.value != null ? String(param.value) : ""}
            onChange={(e) => updateParamValue(index, e.target.value)}
            placeholder={placeholder}
          />
        );
    }
  };

  const handleSave = async () => {
    if (saving) return;
    if (!currentAgentId) {
      message.error(t("agentConfig.skill.noAgentSelected"));
      return;
    }

    setHasSubmitted(true);

    const emailOptions = currentParams.filter(({ name }) =>
      name === "email_receive_enabled" || name === "email_send_enabled");
    if (emailOptions.length && !emailOptions.some(({ value }) => value === true)) {
      message.error(t("agentConfig.skill.selectEmailOperation", "Select at least one email operation."));
      return;
    }
    // Validate required params manually (replacing antd Form.validateFields)
    for (const [index, param] of currentParams.entries()) {
      if (!visibleIndices.has(index) && param.name.startsWith("email_")) continue;
      if (skillRequiresKbSelection && param.name === kbParamName) {
        if (param.required && selectedKbIds.length === 0) {
          message.error(t("toolConfig.validation.selectKb"));
          return;
        }
        continue;
      }
      if (param.required && !(param.configured && param.value == null)) {
        const value = param.value;
        const empty =
          value === undefined ||
          value === null ||
          value === "" ||
          (Array.isArray(value) && value.length === 0);
        if (empty) {
          message.error(t("toolConfig.validation.required"));
          return;
        }
      }
    }

    const paramsToSave = currentParams.flatMap((param, index) => {
      if (!visibleIndices.has(index) && param.name.startsWith("email_")) return [];
      const value =
        skillRequiresKbSelection && param.name === kbParamName ? selectedKbIds : param.value;
      if (skill.config_source !== "tool") return { ...param, value };
      const original = skill.config_values && Object.hasOwn(skill.config_values, param.name)
        ? skill.config_values[param.name]
        : initialParams.find((field) => field.name === param.name)?.value;
      return {
        ...param,
        value,
        changed: param.changed === true || JSON.stringify(value ?? null) !== JSON.stringify(original ?? null),
      };
    });

    setSaving(true);
    try {
      await onSave?.(paramsToSave);
    } catch (error) {
      message.error(error instanceof Error ? error.message : t("agentConfig.skills.saveFailed"));
      return;
    } finally {
      setSaving(false);
    }
    message.success(t("toolConfig.message.saveSuccess"));
    onCancel();
  };

  return (
    <ParamDialog
      variant="skill"
      open={isOpen}
      title={skill.name}
      onClose={onCancel}
      onConfirm={handleSave}
      confirmLoading={saving}
      confirmText={t("common.save")}
      cancelText={t("common.cancel")}
      zIndex={zIndex}
      maskClosable={maskClosable}
    >
      {currentParams.length > 0 ? (
        currentParams.map((param, index) => {
          if (!visibleIndices.has(index)) return null;
          const description = getLocalizedDescription(param);
          const label = param.name.endsWith("_enabled") && param.name.startsWith("email_")
            ? description || param.name
            : param.name.startsWith("email_") ? param.name.split("__").at(-1) ?? param.name : param.name;
          const isKbParam =
            skillRequiresKbSelection && param.name === kbParamName;

          if (param.type === "boolean" && !isKbParam) {
            return (
              <ParamField
                key={param.name}
                label={label}
                required={param.required}
                info={!!description}
                infoText={description}
              >
                <ParamSwitch
                  checked={!!param.value}
                  onChange={(value) => updateParamValue(index, value)}
                />
              </ParamField>
            );
          }

          return (
            <ParamField
              key={param.name}
              label={label}
              required={param.required}
              info={!!description}
              infoText={description}
            >
              {renderParamInput(param, index)}
            </ParamField>
          );
        })
      ) : (
        <div style={{ textAlign: "center", padding: "24px 0", color: "#999" }}>
          {t("agentConfig.skill.noParams")}
        </div>
      )}

      {/* Knowledge Base Selector Modal */}
      <KnowledgeSelectorDrawer
        isOpen={kbSelectorVisible}
        onClose={() => setKbSelectorVisible(false)}
        onConfirm={handleKbConfirm}
        selectedIds={selectedKbIds}
        toolType={skillToolType}
        knowledgeBases={knowledgeBases}
        isLoading={kbLoading}
        onSync={async () => {
          try {
            await refreshKnowledgeBases({ throwOnError: true });
            message.success(t("knowledgeBase.message.syncSuccess"));
          } catch (error) {
            log.error("Failed to sync knowledge bases:", error);
            message.error(t("knowledgeBase.message.syncError"));
          }
        }}
        syncLoading={kbLoading}
      />
    </ParamDialog>
  );
}
