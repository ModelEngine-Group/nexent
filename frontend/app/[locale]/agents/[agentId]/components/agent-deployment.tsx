// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useTranslation } from "react-i18next";
import { Checkbox, Form, Switch, Row, Col } from "antd";
import { AgentSettingHint } from "./agent-setting-hint";

import { useAgentStore } from "@/stores/agentStore";
import { useAuthorizationContext } from "@/components/providers/AuthorizationProvider";
import { useAgentReadOnly } from "@/hooks/agent/useAgentReadOnly";
import { ResourceGrantField } from "@/components/common/resource-grant/ResourceGrantField";

interface AgentDeploymentProps {
  highFidelity?: boolean;
}

export function AgentDeploymentOptions({
  highFidelity = false,
}: AgentDeploymentProps = {}) {
  const { t } = useTranslation("common");
  const editedAgent = useAgentStore((state) => state.editedAgent!);
  const updateAgent = useAgentStore((state) => state.updateAgentConfig);
  const isReadOnly = useAgentReadOnly();

  return (
    <>
      <AgentSettingHint
        label={t(
          highFidelity ? "agent.highFidelity.mainAgent" : "agent.isMainAgent"
        )}
        hint={t("agent.deployment.isMainAgentTooltip")}
      >
        <Checkbox
          checked={editedAgent.is_main_agent ?? false}
          disabled={isReadOnly}
          onChange={(event) =>
            updateAgent({ is_main_agent: event.target.checked })
          }
        >
          {t(
            highFidelity ? "agent.highFidelity.mainAgent" : "agent.isMainAgent"
          )}
        </Checkbox>
      </AgentSettingHint>
      <AgentSettingHint
        label={t(
          highFidelity
            ? "agent.highFidelity.a2a"
            : "agent.deployment.a2aEnabled"
        )}
        hint={t("agent.deployment.a2aEnabledTooltip")}
      >
        <Checkbox
          checked={editedAgent.is_a2a ?? false}
          disabled={isReadOnly}
          onChange={(event) => updateAgent({ is_a2a: event.target.checked })}
        >
          {t(
            highFidelity
              ? "agent.highFidelity.a2a"
              : "agent.deployment.a2aEnabled"
          )}
        </Checkbox>
      </AgentSettingHint>
    </>
  );
}

export default function AgentDeployment({
  highFidelity = false,
}: AgentDeploymentProps = {}) {
  const { t } = useTranslation("common");
  const { user } = useAuthorizationContext();
  const editedAgent = useAgentStore((state) => state.editedAgent!);
  const updateAgent = useAgentStore((state) => state.updateAgentConfig);
  const agentId = useAgentStore((state) => state.agentId);
  const isReadOnly = useAgentReadOnly();

  const grant = (
    <ResourceGrantField
      resourceType="agent"
      resourceId={agentId === null ? undefined : String(agentId)}
      tenantId={user?.tenantId ?? null}
      value={editedAgent.grant}
      // Without a change handler the field only views the grants.
      onChange={isReadOnly ? undefined : (next) => updateAgent({ grant: next })}
      help={t("resourceGrant.agentHelp")}
    />
  );

  if (highFidelity) {
    return (
      <div className="w-fit max-w-full [overflow-wrap:anywhere]">{grant}</div>
    );
  }

  return (
    <div className="w-full">
      {grant}
      <Row gutter={[16, 0]}>
        {/* Is Main Agent */}
        <Col xs={24} sm={12}>
          <Form.Item
            label={t("agent.isMainAgent")}
            className="mb-3"
            tooltip={t("agent.deployment.isMainAgentTooltip")}
          >
            <Switch
              checked={editedAgent.is_main_agent ?? false}
              onChange={(checked) => updateAgent({ is_main_agent: checked })}
            />
          </Form.Item>
        </Col>

        {/* A2A Enabled */}
        <Col xs={24} sm={12}>
          <Form.Item
            label={t("agent.deployment.a2aEnabled")}
            className="mb-3"
            tooltip={t("agent.deployment.a2aEnabledTooltip")}
          >
            <Switch
              checked={editedAgent.is_a2a ?? false}
              onChange={(checked) => updateAgent({ is_a2a: checked })}
            />
          </Form.Item>
        </Col>
      </Row>
    </div>
  );
}
