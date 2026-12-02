// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useRef, useState } from "react";
import { Alert, Button, Tag } from "antd";
import { CircleArrowUp, Globe, Pin } from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  AgentDrawer,
  toLocalCard,
  toExternalCard,
} from "@/components/resource-picker/AgentDrawer";
import { usePublishedAgentList } from "@/hooks/agent/usePublishedAgentList";
import { useExternalAgents } from "@/hooks/agent/useExternalAgents";
import { useAgentStore } from "@/stores/agentStore";
import { synchronizeExternalAgentRelations } from "@/lib/externalAgentRelations";
import { formatAgentVersion } from "@/lib/agentVersionLabel";
import { a2aClientService } from "@/services/a2aService";
import { ApiError } from "@/services/api";
import type { Agent } from "@/types/agentConfig";

type Relation = NonNullable<Agent["sub_agent_relations"]>[number];
type Version = { versionNo: number; versionName?: string };

export function collaboratorBinding(relation: Relation) {
  return relation.bound_version_no === undefined
    ? relation.version_no
    : relation.bound_version_no;
}

/** Configuration-specific persistence, including partial-success retry bookkeeping. */
export function AgentConfigurationDrawer({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation("common");
  const agentId = useAgentStore((state) => state.agentId);
  const editedAgent = useAgentStore((state) => state.editedAgent);
  const internal = usePublishedAgentList();
  const external = useExternalAgents();
  const [pending, setPending] = useState<Record<number, Version>>({});
  const [original, setOriginal] = useState<Relation[]>([]);
  const refreshInternal = internal.invalidate;
  const synchronizedIds = useRef<number[]>([]);
  const session = useRef<{ open: boolean; agentId: number | null }>({
    open: false,
    agentId: null,
  });
  useEffect(() => {
    if (
      open &&
      (!session.current.open || session.current.agentId !== agentId)
    ) {
      synchronizedIds.current = [
        ...(editedAgent?.external_sub_agent_id_list ?? []),
      ];
      setOriginal(
        (editedAgent?.sub_agent_relations ?? []).map((relation) => ({
          ...relation,
          version_no: collaboratorBinding(relation),
        }))
      );
      setPending({});
      void refreshInternal();
    }
    session.current = { open, agentId };
  }, [open, agentId, editedAgent, refreshInternal]);
  const internalAgents = internal.availableAgents.filter(
    (agent) => Number(agent.id) !== agentId
  );
  const published = new Map(
    internalAgents.flatMap((agent) => {
      const versionNo = agent.current_version_no;
      return versionNo && versionNo > 0
        ? [
            [
              Number(agent.id),
              { versionNo, versionName: agent.version_name },
            ] as const,
          ]
        : [];
    })
  );
  const bound = new Map(
    original.map((relation) => [relation.agent_id, relation])
  );
  const targetFor = (id: number) => {
    const relation = bound.get(id);
    const target = published.get(id);
    return relation && target && relation.version_no !== target.versionNo
      ? target
      : undefined;
  };
  const selected = [
    ...(editedAgent?.sub_agent_id_list ?? []).map((id) => ({
      id: `internal-${id}`,
      label:
        internal.availableAgents.find((agent) => Number(agent.id) === id)
          ?.display_name ||
        internal.availableAgents.find((agent) => Number(agent.id) === id)
          ?.name ||
        String(id),
    })),
    ...(editedAgent?.external_sub_agent_id_list ?? []).map((id) => ({
      id: `external-${id}`,
      label:
        external.availableAgents.find((agent) => Number(agent.id) === id)
          ?.name || String(id),
    })),
  ];
  return (
    <AgentDrawer
      key={agentId ?? "new"}
      open={open}
      onClose={onClose}
      selected={selected}
      toSelectedItem={(item) => ({
        id: item.id,
        label: item.name,
        ...(item.id.startsWith("internal-")
          ? published.get(Number(item.id.slice(9)))
          : {}),
      })}
      renderSelectionNotice={(selection, saving) => {
        const updates = selection.flatMap(({ id }) => {
          if (!id.startsWith("internal-")) return [];
          const agent = Number(id.slice(9));
          const target = targetFor(agent);
          const binding = bound.get(agent)?.version_no;
          return target && binding && binding > 0
            ? [[agent, target] as const]
            : [];
        });
        if (!updates.length) return null;
        const remaining = updates.filter(([id]) => !pending[id]);
        return (
          <Alert
            type="warning"
            showIcon
            title={t("agent.collaborative.version.notice")}
            action={
              <Button
                type="text"
                size="small"
                className="enabled:!text-[var(--palette-orange-70)] enabled:hover:!bg-[var(--color-alert-subtler)]"
                disabled={saving || remaining.length === 0}
                onClick={() =>
                  setPending((current) => ({
                    ...current,
                    ...Object.fromEntries(remaining),
                  }))
                }
              >
                {t("agent.collaborative.version.updateAll")}
              </Button>
            }
          />
        );
      }}
      renderCardDetails={(item, selectedInDrawer) => {
        if (!item.id.startsWith("internal-")) return {};
        if (!selectedInDrawer) return { compact: true };
        const id = Number(item.id.slice(9));
        const relation = bound.get(id);
        if (!relation) return { compact: true };
        const binding = relation.version_no;
        const target = targetFor(id);
        const rollback = Boolean(
          binding && target && target.versionNo < binding
        );
        const staged = pending[id];
        const bindingLabel =
          binding && binding > 0
            ? t("agent.collaborative.version.bound", {
                version: formatAgentVersion(binding),
              })
            : t("agent.collaborative.version.unbound");
        const pendingLabel =
          staged &&
          t("agent.collaborative.version.pending", {
            version: formatAgentVersion(staged.versionNo),
          });
        const actionLabel = staged
          ? t("agent.collaborative.version.undo")
          : target &&
            t(
              rollback
                ? "agent.collaborative.version.switchTo"
                : "agent.collaborative.version.updateTo",
              { version: formatAgentVersion(target.versionNo) }
            );
        return {
          compact: true,
          versionDetails: (
            <div className="flex min-w-0 flex-wrap items-center gap-1 text-xs text-muted-foreground">
              <span className="inline-flex items-center gap-0.5 whitespace-nowrap">
                <Pin size={11} aria-hidden="true" />
                {bindingLabel}
              </span>
              {binding &&
                binding > 0 &&
                relation.bound_version_available === false && (
                  <Tag color="warning" className="!m-0">
                    {t("agent.collaborative.version.unavailable")}
                  </Tag>
                )}
              {pendingLabel ? (
                <Tag color="blue" className="!m-0">
                  {pendingLabel}
                </Tag>
              ) : (
                target && (
                  <Tag
                    color="warning"
                    className="!m-0"
                    icon={<CircleArrowUp size={11} aria-hidden="true" />}
                  >
                    {t(
                      rollback
                        ? "agent.collaborative.version.published"
                        : "agent.collaborative.version.latest",
                      {
                        version: formatAgentVersion(target.versionNo),
                      }
                    )}
                  </Tag>
                )
              )}
            </div>
          ),
          actions: actionLabel && (
            <Button
              size="small"
              type={staged ? "default" : "primary"}
              className="!h-5 w-20 !px-1.5 !text-[11px]"
              title={actionLabel}
              classNames={{ content: "min-w-0 truncate" }}
              onClick={() => {
                if (staged) {
                  setPending((current) => {
                    const next = { ...current };
                    delete next[id];
                    return next;
                  });
                } else if (target) {
                  setPending((current) => ({ ...current, [id]: target }));
                }
              }}
            >
              {actionLabel}
            </Button>
          ),
        };
      }}
      categories={[
        {
          key: "internal",
          label: t("resourcePicker.tab.localAgent", "本地智能体"),
          loading: internal.isLoading,
          error: internal.error?.message,
          items: internalAgents.map((agent) => ({
            ...toLocalCard(agent),
            id: `internal-${agent.id}`,
            version: agent.current_version_no
              ? formatAgentVersion(agent.current_version_no)
              : undefined,
          })),
        },
        {
          key: "external",
          supportsTagFilter: false,
          label: t("resourcePicker.tab.externalAgent", "外部智能体"),
          loading: external.isLoading,
          error: external.error?.message,
          icon: <Globe size={20} />,
          items: external.availableAgents.map((agent) => ({
            ...toExternalCard(agent),
            id: `external-${agent.id}`,
          })),
        },
      ]}
      onRefresh={() => {
        void internal.invalidate();
        void external.invalidate();
      }}
      onConfirm={async (selection) => {
        const relations = selection
          .filter((item) => item.id.startsWith("internal-"))
          .map((item) => {
            const id = Number(item.id.slice(9));
            const retained = bound.get(id);
            const chosen =
              pending[id] ??
              (!retained && item.versionNo
                ? { versionNo: item.versionNo, versionName: item.versionName }
                : undefined);
            if (!chosen && retained) return retained;
            if (!chosen)
              throw new Error(t("agent.collaborative.version.changed"));
            return {
              agent_id: id,
              version_no: chosen.versionNo,
              version_name: chosen.versionName,
              bound_version_no: chosen.versionNo,
              bound_version_name: chosen.versionName,
              bound_version_available: true,
              current_published_version_no: chosen.versionNo,
              current_published_version_name: chosen.versionName,
            };
          });
        const externalIds = selection
          .filter((item) => item.id.startsWith("external-"))
          .map((item) => Number(item.id.slice(9)));
        if (agentId) {
          const {
            synchronizedIds: nextIds,
            succeeded,
            failed,
          } = await synchronizeExternalAgentRelations(
            Number(agentId),
            synchronizedIds.current,
            externalIds,
            a2aClientService
          );
          synchronizedIds.current = nextIds;
          if (failed > 0) {
            if (succeeded > 0)
              useAgentStore.getState().updateExternalSubAgentIds(nextIds);
            throw new Error(
              succeeded > 0
                ? t("a2a.service.syncRelationsPartialFailed", {
                    succeeded,
                    failed,
                  })
                : t("a2a.service.addRelationFailed")
            );
          }
        }
        if (useAgentStore.getState().agentId !== agentId) {
          throw new Error(t("a2a.service.addRelationFailed"));
        }
        const previous = original;
        const previousVersions = new Map(
          previous.map((relation) => [relation.agent_id, relation.version_no])
        );
        if (
          relations.length !== previous.length ||
          relations.some(
            (relation) =>
              previousVersions.get(relation.agent_id) !== relation.version_no
          )
        ) {
          try {
            await useAgentStore
              .getState()
              .saveCollaborators(previous, relations);
          } catch (error) {
            if (
              error instanceof ApiError &&
              (error.code === "collaborator_version_changed" ||
                error.code === "collaborator_binding_changed")
            ) {
              void internal.invalidate();
              throw new Error(t("agent.collaborative.version.changed"));
            }
            throw error;
          }
        }
        const store = useAgentStore.getState();
        const currentExternalIds =
          store.savedAgent?.external_sub_agent_id_list ?? [];
        if (
          externalIds.length !== currentExternalIds.length ||
          externalIds.some((id) => !currentExternalIds.includes(id))
        ) {
          store.updateExternalSubAgentIds(externalIds);
        }
      }}
    />
  );
}
