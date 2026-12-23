// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { ResourceVersions } from "@/components/evolution/ResourceVersions";
import { SELECTED_RESOURCE_HOVER } from "@/const/selectedResourceStyles";
import { useMemo, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { App, Button, Tag, Tooltip } from "antd";
import {
  ChevronRight,
  Eye,
  Pencil,
  Settings,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";

import { useSkillList } from "@/hooks/agent/useSkillList";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import { refreshDraftResourceBindings, useAgentStore } from "@/stores/agentStore";
import { fetchSkillInstanceConfig, saveSkillInstance } from "@/services/agentConfigService";
import type { Skill, SkillParam } from "@/types/agentConfig";
import SkillDetailModal from "@/components/skill/SkillDetailModal";
import SkillConfigModal from "@/components/skill-config/SkillConfigModal";

type SkillSourceKey = "official" | "custom";

const SOURCE_META: Record<
  SkillSourceKey,
  { label: string; dot: string; accentClass: string }
> = {
  official: {
    label: "skillPool.group.official",
    dot: "bg-emerald-500",
    accentClass: "bg-emerald-500/10 text-emerald-600",
  },
  custom: {
    label: "skillPool.group.custom",
    dot: "bg-violet-500",
    accentClass: "bg-violet-500/10 text-violet-600",
  },
};

interface SelectedSkillGroup {
  key: SkillSourceKey;
  skills: Skill[];
}

type PersistedSkill = Skill & {
  skill_name?: string;
  skill_description?: string;
  skill_content?: string;
};

// A draft summary may redact all inline fields. The dialog fetches the authorized schema.
function hasConfiguration(skill: Skill) {
  return skill.config_source === "tool" || Boolean(skill.config_schemas?.length);
}

function toSourceKey(source?: string): SkillSourceKey {
  return (source || "").trim() === "official" ? "official" : "custom";
}

interface SelectedSkillManagementProps {
  readonly currentAgentId?: number;
  readonly isReadOnly?: boolean;
  readonly onEditSkill?: (skill: Skill) => void;
  readonly hideEmpty?: boolean;
  readonly highFidelity?: boolean;
  readonly addEntry?: ReactNode;
}

export default function SelectedSkillManagement({
  currentAgentId,
  isReadOnly = false,
  onEditSkill,
  hideEmpty = false,
  highFidelity = false,
  addEntry,
}: SelectedSkillManagementProps) {
  const { t } = useTranslation("common");
  const { confirm } = useConfirmModal();
  const { message } = App.useApp();
  const selectedSkills = useAgentStore(
    (state) => state.editedAgent?.skills ?? []
  );
  const updateSkills = useAgentStore((state) => state.updateSkills);
  const { skills: catalogSkillData } = useSkillList({ enabled: true });
  const catalogSkills = useMemo(
    () => (catalogSkillData ?? []) as Skill[],
    [catalogSkillData]
  );
  const [detailSkill, setDetailSkill] = useState<Skill | null>(null);
  const [configSkill, setConfigSkill] = useState<Skill | null>(null);
  const [collapsedGroups, setCollapsedGroups] = useState<
    Record<SkillSourceKey, boolean>
  >({ official: false, custom: false });

  // Agent detail responses contain persisted skill-instance values, while the
  // skill catalog owns display metadata such as name, tags, and source. Merge
  // them by ID so an agent reloaded after saving keeps both its selection and
  // the canonical card content.
  const groupedSkills = useMemo<SelectedSkillGroup[]>(() => {
    const catalogById = new Map(
      catalogSkills.map((skill: Skill) => [Number(skill.skill_id), skill])
    );
    const grouped = new Map<SkillSourceKey, Skill[]>([
      ["official", []],
      ["custom", []],
    ]);

    selectedSkills.forEach((selectedSkill) => {
      const persistedSkill = selectedSkill as PersistedSkill;
      const canonicalSkill = catalogById.get(Number(selectedSkill.skill_id));
      const hydratedSkill: Skill = {
        ...canonicalSkill,
        ...selectedSkill,
        blocked_by_denylist:
          canonicalSkill?.blocked_by_denylist ??
          selectedSkill.blocked_by_denylist,
        skill_id: Number(selectedSkill.skill_id),
        name:
          selectedSkill.name ||
          persistedSkill.skill_name ||
          canonicalSkill?.name ||
          "",
        description:
          selectedSkill.description ||
          persistedSkill.skill_description ||
          canonicalSkill?.description ||
          "",
        source: selectedSkill.source || canonicalSkill?.source || "custom",
        tags: selectedSkill.tags || canonicalSkill?.tags || [],
        content:
          selectedSkill.content ||
          persistedSkill.skill_content ||
          canonicalSkill?.content ||
          "",
        config_schemas:
          selectedSkill.config_schemas ??
          canonicalSkill?.config_schemas ??
          null,
        config_values:
          selectedSkill.config_values ?? canonicalSkill?.config_values ?? null,
      };
      grouped.get(toSourceKey(hydratedSkill.source))!.push(hydratedSkill);
    });

    return (["official", "custom"] as SkillSourceKey[])
      .map((key) => ({ key, skills: grouped.get(key)! }))
      .filter((group) => group.skills.length > 0);
  }, [catalogSkills, selectedSkills]);

  const removeSkill = (skillId: number) => {
    const agentId = useAgentStore.getState().agentId;
    const remove = () => {
      const state = useAgentStore.getState();
      if (state.agentId !== agentId || state.isReadOnly || isReadOnly) return;
      updateSkills(
        (state.editedAgent?.skills ?? []).filter(
          (skill) => Number(skill.skill_id) !== skillId
        )
      );
    };
    const skill = groupedSkills
      .flatMap((group) => group.skills)
      .find((item) => Number(item.skill_id) === skillId);
    if (skill?.blocked_by_denylist) {
      confirm({
        title: t("skillPool.remove"),
        content: t("resourceDenylist.removeWarning"),
        onOk: remove,
      });
    } else remove();
  };

  const openConfig = async (skill: Skill) => {
    if (skill.config_source !== "tool" || !currentAgentId) {
      setConfigSkill(skill);
      return;
    }
    try {
      const config = await fetchSkillInstanceConfig(skill.skill_id, currentAgentId);
      setConfigSkill({ ...skill, ...config });
    } catch {
      message.error(t("nl2agent.resourceBinding.loadExistingConfigFailed"));
    }
  };

  const saveConfig = async (skill: Skill, params: SkillParam[]) => {
    const configValues: Record<string, unknown> = {};
    params.forEach((param) => {
      if (param.changed !== false) configValues[param.name] = param.value;
    });
    if (skill.config_source === "tool" && currentAgentId) {
      if (!Object.keys(configValues).length) return;
      const result = await saveSkillInstance(skill.skill_id, currentAgentId, true, 0, configValues);
      if (!result.success) throw new Error(result.message);
      if (!(await refreshDraftResourceBindings(currentAgentId))) {
        message.warning(t("nl2agent.resourceBinding.syncFailed"));
      }
      return;
    }
    updateSkills(
      selectedSkills.map((selectedSkill) =>
        Number(selectedSkill.skill_id) === Number(skill.skill_id)
          ? { ...selectedSkill, config_values: configValues }
          : selectedSkill
      )
    );
    setConfigSkill(null);
  };

  if (selectedSkills.length === 0 && !(highFidelity && addEntry)) {
    if (hideEmpty) return null;
    return (
      <div className="flex h-full items-center justify-center rounded-lg border border-dashed border-gray-200 py-10 text-sm text-gray-400">
        {t("skillPool.noSkillsSelected")}
      </div>
    );
  }

  if (highFidelity) {
    return (
      <>
        <div className="grid grid-cols-1 gap-4 @min-[640px]/agent-config:grid-cols-2">
          {groupedSkills.flatMap((group) =>
            group.skills.map((skill) => {
              const canEditSkill =
                !isReadOnly &&
                skill.permission === "EDIT" &&
                Boolean(onEditSkill);
              const canConfigure = hasConfiguration(skill);
              const detailActionLabel = t(
                canEditSkill
                  ? "skillManagement.edit.title"
                  : "skillPool.viewDetails"
              );

              return (
                <div
                  key={skill.skill_id}
                  data-testid={`agent-selected-skill-${skill.skill_id}`}
                  className={`flex h-12 min-w-0 items-center gap-2 rounded-[4px] border border-[#d9d9d9] bg-white px-2 ${SELECTED_RESOURCE_HOVER}`}
                >
                  <Sparkles
                    size={18}
                    className="shrink-0 text-[#78a7f8]"
                    aria-hidden="true"
                  />
                  <div className="flex min-w-0 flex-1 items-center gap-2 overflow-hidden">
                    <Tooltip title={skill.name}>
                      <span className="min-w-0 flex-1 truncate text-sm leading-[22px] text-[#191919]">
                        {skill.name}
                      </span>
                    </Tooltip>
                    {skill.blocked_by_denylist && (
                      <Tag>{t("resourceDenylist.existingBinding")}</Tag>
                    )}
                    {(skill.tags || []).slice(0, 2).map((tag) => (
                      <span
                        key={tag}
                        className="shrink-0 rounded-[var(--radius-control)] bg-[#f5f5f5] px-1 text-[10px] leading-4 text-[#595959]"
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                  <Tooltip title={detailActionLabel}>
                    <Button
                      type="text"
                      size="small"
                      icon={
                        canEditSkill ? <Pencil size={14} /> : <Eye size={14} />
                      }
                      aria-label={`${detailActionLabel} ${skill.name}`}
                      onClick={() => {
                        if (canEditSkill) {
                          onEditSkill?.(skill);
                          return;
                        }
                        setDetailSkill(skill);
                      }}
                      className="!size-6 !shrink-0 !p-0 !text-[#777777]"
                    />
                  </Tooltip>
                  {canConfigure ? (
                    <Tooltip title={t("skillPool.configure")}>
                      <Button
                        type="text"
                        size="small"
                        icon={<Settings size={14} />}
                        aria-label={`${t("skillPool.configure")} ${skill.name}`}
                        disabled={isReadOnly}
                        onClick={() => void openConfig(skill)}
                        className="!size-6 !shrink-0 !p-0 !text-[#777777]"
                      />
                    </Tooltip>
                  ) : null}
                  <Tooltip title={t("skillPool.remove")}>
                    <Button
                      type="text"
                      size="small"
                      icon={<Trash2 size={14} />}
                      aria-label={`${t("skillPool.remove")} ${skill.name}`}
                      disabled={isReadOnly}
                      onClick={() => removeSkill(skill.skill_id)}
                      className="!size-6 !shrink-0 !p-0 !text-[#777777] hover:!text-red-500"
                    />
                  </Tooltip>
                </div>
              );
            })
          )}
          {addEntry}
        </div>
        <SkillDetailModal
          skill={detailSkill}
          bindingAction={
            currentAgentId && !isReadOnly && detailSkill ? (
              <ResourceVersions
                agent={currentAgentId}
                kind="skill"
                resourceId={detailSkill.skill_id}
                name={detailSkill.name}
              />
            ) : null
          }
          open={Boolean(detailSkill)}
          onClose={() => setDetailSkill(null)}
        />
        {configSkill ? (
          <SkillConfigModal
            isOpen
            onCancel={() => setConfigSkill(null)}
            onSave={(params) => saveConfig(configSkill, params)}
            skill={configSkill}
            initialParams={configSkill.config_schemas || []}
            currentAgentId={currentAgentId}
          />
        ) : null}
      </>
    );
  }

  return (
    <>
      <div className="h-full overflow-y-auto pr-1">
        <div className="mb-3 text-sm font-medium text-gray-700">
          {t("skillPool.selectedSkillsLabel")}{" "}
          <span className="text-xs text-gray-400">
            ({selectedSkills.length})
          </span>
        </div>
        <div className="space-y-4">
          {groupedSkills.map((group) => {
            const isCollapsed = collapsedGroups[group.key];
            const sourceMeta = SOURCE_META[group.key];

            return (
              <div
                key={group.key}
                className="overflow-hidden rounded-lg border border-gray-200 bg-white"
              >
                <button
                  type="button"
                  onClick={() =>
                    setCollapsedGroups((current) => ({
                      ...current,
                      [group.key]: !current[group.key],
                    }))
                  }
                  className={`flex w-full items-center gap-1.5 px-3 py-2 text-left transition-colors hover:bg-gray-50 ${
                    !isCollapsed ? "border-b border-gray-100" : ""
                  }`}
                >
                  <ChevronRight
                    className={`size-3.5 shrink-0 text-gray-400 transition-transform ${
                      !isCollapsed ? "rotate-90" : ""
                    }`}
                  />
                  <span
                    className={`size-1.5 shrink-0 rounded-full ${sourceMeta.dot}`}
                  />
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${sourceMeta.accentClass}`}
                  >
                    {t(sourceMeta.label)}
                  </span>
                  <span className="text-[10px] text-gray-400">
                    {group.skills.length}
                  </span>
                </button>

                {!isCollapsed ? (
                  <div className="divide-y divide-gray-100">
                    {group.skills.map((skill) => {
                      const canEditSkill =
                        !isReadOnly &&
                        skill.permission === "EDIT" &&
                        Boolean(onEditSkill);

                      return (
                        <div
                          key={skill.skill_id}
                          className="group flex items-center gap-3 px-3 py-2"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-2">
                              <span className="truncate text-sm font-medium text-gray-800">
                                {skill.name}
                              </span>
                              {skill.blocked_by_denylist && (
                                <Tag>
                                  {t("resourceDenylist.existingBinding")}
                                </Tag>
                              )}
                              {(skill.tags || []).slice(0, 2).map((tag) => (
                                <span
                                  key={tag}
                                  className="shrink-0 rounded bg-blue-50 px-1.5 py-0.5 text-[10px] text-blue-600"
                                >
                                  {tag}
                                </span>
                              ))}
                            </div>
                            {skill.description ? (
                              <p className="truncate text-xs text-gray-400">
                                {skill.description}
                              </p>
                            ) : null}
                          </div>
                          <Tooltip
                            title={t(
                              canEditSkill
                                ? "skillManagement.edit.title"
                                : "skillPool.viewDetails"
                            )}
                          >
                            <button
                              type="button"
                              className="flex size-7 items-center justify-center rounded-md text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600"
                              onClick={() => {
                                if (canEditSkill) {
                                  onEditSkill?.(skill);
                                  return;
                                }
                                setDetailSkill(skill);
                              }}
                            >
                              {canEditSkill ? (
                                <Pencil className="size-4" />
                              ) : (
                                <Eye className="size-4" />
                              )}
                            </button>
                          </Tooltip>
                          {hasConfiguration(skill) ? (
                            <Tooltip title={t("skillPool.configure")}>
                              <button
                                type="button"
                                disabled={isReadOnly}
                                className="flex size-7 items-center justify-center rounded-md text-gray-400 transition-colors hover:bg-gray-100 hover:text-gray-600 disabled:cursor-not-allowed disabled:opacity-50"
                                onClick={() => void openConfig(skill)}
                              >
                                <Settings className="size-4" />
                              </button>
                            </Tooltip>
                          ) : null}
                          <button
                            type="button"
                            disabled={isReadOnly}
                            className="flex size-7 shrink-0 items-center justify-center rounded-md text-transparent transition-colors hover:bg-red-50 hover:text-red-500 group-hover:text-gray-400 group-focus-within:text-gray-400 disabled:cursor-not-allowed disabled:opacity-50"
                            onClick={() => removeSkill(skill.skill_id)}
                            title={t("skillPool.remove")}
                          >
                            <X className="size-4" />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>

      <SkillDetailModal
        skill={detailSkill}
        open={Boolean(detailSkill)}
        onClose={() => setDetailSkill(null)}
      />
      {configSkill ? (
        <SkillConfigModal
          isOpen
          onCancel={() => setConfigSkill(null)}
          onSave={(params) => saveConfig(configSkill, params)}
          skill={configSkill}
          initialParams={configSkill.config_schemas || []}
          currentAgentId={currentAgentId}
        />
      ) : null}
    </>
  );
}
