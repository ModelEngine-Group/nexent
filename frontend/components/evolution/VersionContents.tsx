// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import {
  Alert,
  Button,
  Card,
  ConfigProvider,
  Empty,
  Flex,
  Modal,
  Spin,
  Tabs,
  Tag,
} from "antd";
import {
  useEvolutionText,
  useEvolutionError,
} from "@/hooks/evolution/useEvolution";
import { useAgentVersionDetail } from "@/hooks/agent/useAgentVersionDetail";
import type {
  AgentVersionDetail,
  ToolInstance,
} from "@/services/agentVersionService";
import { Artifacts } from "./Artifacts";

type Tab = "skill" | "tool";
type Source = NonNullable<AgentVersionDetail["evolution_source"]>;

function SourceLink({ source }: { source: Source }) {
  const e = useEvolutionText();
  const [show, setShow] = useState(false);
  return (
    <>
      <Button type="link" size="small" onClick={() => setShow(true)}>
        {e("versionArtifacts")}
      </Button>
      {show && (
        <Artifacts
          id={source.task_id}
          candidateId={source.candidate_id}
          onClose={() => setShow(false)}
        />
      )}
    </>
  );
}

function Tool({ tool }: { tool: ToolInstance }) {
  const e = useEvolutionText();
  const descriptions = {
    ...tool.parameter_descriptions,
    ...tool.parameter_description_overrides,
  };
  const description = tool.description_override ?? tool.description;
  return (
    <Card
      size="small"
      title={
        (tool.name || tool.origin_name || e("group.tool")) +
        (tool.resource_version_no
          ? " · v" + tool.resource_version_no
          : " · #" + tool.tool_instance_id)
      }
    >
      <Flex vertical gap={8} className="whitespace-pre-wrap break-words">
        <div>
          <Tag>{e(tool.description_override ? "override" : "inherit")}</Tag>
          {description || e("tool_description")}
        </div>
        {Object.keys(descriptions).length > 0 && (
          <strong>{e("tool_parameter_description")}</strong>
        )}
        {Object.entries(descriptions).map(([field, value]) => (
          <div key={field}>
            <Tag>
              {e(
                tool.parameter_description_overrides?.[field]
                  ? "override"
                  : "inherit"
              )}
            </Tag>
            <code>{field}</code> · {value}
          </div>
        ))}
        {Object.entries(tool.visible_params ?? {}).map(([field, value]) => (
          <div key={field}>
            <Tag>{e("preset")}</Tag>
            <code>{field}</code> · {String(value)}
          </div>
        ))}
      </Flex>
    </Card>
  );
}

function VersionView({
  detail,
  tab,
}: {
  detail: AgentVersionDetail;
  tab: Tab;
}) {
  const e = useEvolutionText();
  const skills = detail.skills ?? [],
    tools = detail.tools ?? [];
  return (
    <Tabs
      defaultActiveKey={tab}
      tabBarExtraContent={
        detail.evolution_source && (
          <SourceLink source={detail.evolution_source} />
        )
      }
      items={[
        {
          key: "skill",
          label: e("group.skill") + " (" + skills.length + ")",
          children: skills.length ? (
            <Flex vertical gap={12}>
              {skills.map((skill) => (
                <Card
                  key={skill.skill_id}
                  size="small"
                  title={
                    (skill.name || e("group.skill")) +
                    (skill.resource_version_no
                      ? " · v" + skill.resource_version_no
                      : " · #" + skill.skill_id)
                  }
                >
                  {skill.description}
                  {skill.content && (
                    <div className="mt-2 whitespace-pre-wrap break-words">
                      {skill.content}
                    </div>
                  )}
                </Card>
              ))}
            </Flex>
          ) : (
            <Empty description={e("no_bound_skill")} />
          ),
        },
        {
          key: "tool",
          label: e("group.tool") + " (" + tools.length + ")",
          children: tools.length ? (
            <Flex vertical gap={12}>
              {tools.map((tool) => (
                <Tool key={tool.tool_instance_id} tool={tool} />
              ))}
            </Flex>
          ) : (
            <Empty description={e("no_bound_tool")} />
          ),
        },
      ]}
    />
  );
}

export function VersionContents({
  agentId,
  version,
  tab = "skill",
  detail,
}: {
  agentId: number;
  version: number;
  tab?: Tab;
  detail?: AgentVersionDetail;
}) {
  const e = useEvolutionText();
  const error = useEvolutionError();
  const [show, setShow] = useState(false);
  const query = useAgentVersionDetail(agentId, version, show && !detail);
  const current = detail ?? query.agentVersionDetail;
  return (
    <ConfigProvider componentDisabled={false}>
      <Button
        size="small"
        type="link"
        onClick={(ev) => {
          ev.stopPropagation();
          setShow(true);
        }}
      >
        {detail ? e("versionContent", { version }) : e("liveContent")}
      </Button>
      {detail?.evolution_source && (
        <SourceLink source={detail.evolution_source} />
      )}
      {show && (
        <Modal
          open
          width={720}
          footer={null}
          title={
            (current?.display_name || current?.name || e("agent")) +
            " · v" +
            version
          }
          onCancel={() => setShow(false)}
        >
          {current ? (
            <VersionView detail={current} tab={tab} />
          ) : query.error ? (
            <Alert
              type="error"
              title={error(query.error)}
              action={
                <Button onClick={() => query.refetch()}>{e("load")}</Button>
              }
            />
          ) : (
            <Spin />
          )}
        </Modal>
      )}
    </ConfigProvider>
  );
}
