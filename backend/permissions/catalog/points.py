# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The permission points open to custom roles.

A point is one resource type plus one action; its code is built from the two
parts and never written by hand. Add a point by adding one object to
``PERMISSION_POINTS``.
"""

from __future__ import annotations

from dataclasses import dataclass

from .actions import ACTION_BY_CODE
from .resources import RESOURCE_TYPE_BY_KEY


@dataclass(frozen=True)
class PermissionPoint:
    resource_key: str
    action: str
    description_zh: str
    description_en: str

    @property
    def code(self) -> str:
        return f"{self.resource_key}:{self.action}"

    @property
    def name_zh(self) -> str:
        return ACTION_BY_CODE[self.action].name_zh

    @property
    def name_en(self) -> str:
        return ACTION_BY_CODE[self.action].name_en

    @property
    def resource(self):
        return RESOURCE_TYPE_BY_KEY[self.resource_key]

    @property
    def requires(self) -> tuple[str, ...]:
        """Return the permission points that must accompany this point."""
        dependencies: list[str] = []
        if self.action in _VIEW_DEPENDENT_ACTIONS:
            dependencies.append(f"{self.resource_key}:view")
        if self.action != "view":
            dependencies.extend(
                _CROSS_RESOURCE_DEPENDENCIES.get(self.code, ())
            )
        return tuple(dict.fromkeys(dependencies))


def _point(resource_key: str, action: str, description_zh: str, description_en: str) -> PermissionPoint:
    return PermissionPoint(
        resource_key=resource_key,
        action=action,
        description_zh=description_zh,
        description_en=description_en,
    )


PERMISSION_POINTS: tuple[PermissionPoint, ...] = (
    # 模型管理
    _point("model", "view", "在模型管理中查看已接入的模型及其配置。",
           "See connected models and their settings in Model Management."),
    _point("model", "use", "在对话、智能体、知识库和评测中选择并使用可用的模型。",
           "Choose available models for chats, agents, knowledge bases, and evaluations."),
    _point("model", "create", "接入新模型，填写模型名称和连接信息。",
           "Connect a new model by entering its name and connection details."),
    _point("model", "edit", "修改已接入模型的连接信息和参数。",
           "Update the connection details and parameters of an existing model."),
    _point("model", "delete", "从模型管理中移除已接入的模型。",
           "Remove a connected model from Model Management."),
    _point("model", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # 知识库
    _point("kb", "view", "浏览知识库中的文档和分片，在对话中检索知识库内容。",
           "Browse documents and chunks in a knowledge base and search its content in chats."),
    _point("kb", "create", "创建知识库，设置名称和文档处理方式。",
           "Create a knowledge base and choose how to process its documents."),
    _point("kb", "edit", "修改知识库设置，上传或删除文档，调整文档分片。",
           "Change knowledge base settings, upload or remove documents, and edit chunks."),
    _point("kb", "delete", "删除有权管理的整个知识库，包括库中的文档。",
           "Delete a knowledge base you manage, including its documents."),
    _point("kb", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # 智能体
    _point("agent", "view", "查看智能体列表和详情，使用他人分享给你的智能体。",
           "Browse agent details and use agents shared with you."),
    _point("agent", "create", "创建智能体，为它选择模型并设置提示词。",
           "Create an agent, choose its model, and write its instructions."),
    _point("agent", "edit", "修改已有智能体的提示词、模型和工具配置。",
           "Change an existing agent’s instructions, model, and tools."),
    _point("agent", "delete", "从智能体列表中删除有权管理的智能体。",
           "Delete an agent you manage from the agent list."),
    _point("agent", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # 记忆
    _point("mem.tenant", "view", "在资源管理的“记忆设置”中查看租户配置，浏览租户记忆内容。",
           "View tenant settings under Memory Settings in Resource Management and browse tenant memories."),
    _point("mem.tenant", "create", "添加供本租户使用的记忆内容。",
           "Add memories for use across this tenant."),
    _point("mem.tenant", "edit", "调整租户的记忆设置，修改已有的租户记忆内容。",
           "Change tenant memory settings and edit existing tenant memories."),
    _point("mem.tenant", "delete", "从租户记忆中删除选定的记忆内容。",
           "Remove selected entries from the tenant’s memories."),
    _point("mem.tenant", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # 评测
    _point("evaluation", "view", "查看评测任务的运行状态和评测结果。",
           "Check the status and results of evaluation tasks."),
    _point("evaluation", "create", "创建评测任务，选择评测对象和评测数据。",
           "Create an evaluation task and choose what to evaluate and which data to use."),
    _point("evaluation", "edit", "调整已有评测任务的配置和评测参数。",
           "Change the settings and parameters of an existing evaluation task."),
    _point("evaluation", "delete", "从评测列表中删除有权管理的评测任务。",
           "Remove an evaluation task you manage from the list."),
    _point("evaluation", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # 智能体市场管理
    _point("agent_market", "view", "查看智能体的上架申请和审核状态。",
           "See agent listing requests and their review status."),
    _point("agent_market", "create", "提交智能体的上架申请，申请在市场中展示。",
           "Submit a request to list an agent in the marketplace."),
    _point("agent_market", "edit", "修改智能体上架时填写的介绍等信息。",
           "Update the description and other details of an agent listing."),
    _point("agent_market", "delete", "删除智能体的市场上架记录。",
           "Remove an agent listing from the marketplace."),
    _point("agent_market", "audit", "审核智能体的上架申请，决定通过或驳回。",
           "Approve or reject requests to list agents in the marketplace."),
    _point("agent_market", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # MCP 市场管理
    _point("mcp_market", "view", "查看 MCP 服务的上架申请和审核状态。",
           "See MCP service listing requests and their review status."),
    _point("mcp_market", "create", "提交 MCP 服务的上架申请，申请在市场中展示。",
           "Submit a request to list a MCP service in the marketplace."),
    _point("mcp_market", "edit", "修改 MCP 服务上架时填写的介绍等信息。",
           "Update the description and other details of a MCP service listing."),
    _point("mcp_market", "delete", "删除 MCP 服务的市场上架记录。",
           "Remove a MCP service listing from the marketplace."),
    _point("mcp_market", "audit", "审核 MCP 服务的上架申请，决定通过或驳回。",
           "Approve or reject requests to list MCP services in the marketplace."),
    _point("mcp_market", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # MCP 服务管理
    _point("mcp", "view", "查看已接入的 MCP 服务和每个服务提供的工具。",
           "Browse connected MCP services and the tools each service provides."),
    _point("mcp", "create", "接入新的 MCP 服务，供智能体调用其中的工具。",
           "Connect an MCP service so agents can call its tools."),
    _point("mcp", "edit", "修改已接入的 MCP 服务的连接信息和配置。",
           "Update the connection details and settings of an MCP service."),
    _point("mcp", "delete", "移除已接入的 MCP 服务，停止通过该服务提供工具。",
           "Remove a connected MCP service and its tools from the list of available services."),
    _point("mcp", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # 技能市场管理
    _point("skill_market", "view", "查看技能的上架申请和审核状态。",
           "See skill listing requests and their review status."),
    _point("skill_market", "create", "提交技能的上架申请，申请在市场中展示。",
           "Submit a request to list a skill in the marketplace."),
    _point("skill_market", "edit", "修改技能上架时填写的介绍等信息。",
           "Update the description and other details of a skill listing."),
    _point("skill_market", "delete", "删除技能的市场上架记录。",
           "Remove a skill listing from the marketplace."),
    _point("skill_market", "audit", "审核技能的上架申请，决定通过或驳回。",
           "Approve or reject requests to list skills in the marketplace."),
    _point("skill_market", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # 技能管理
    _point("skill", "view", "浏览可用的技能，查看技能说明和使用方法。",
           "Browse available skills and see how to use them."),
    _point("skill", "create", "添加或上传新技能，供智能体使用。",
           "Add or upload a new skill for agents to use."),
    _point("skill", "edit", "修改已有技能的说明和技能内容。",
           "Update the description and contents of an existing skill."),
    _point("skill", "delete", "从技能列表中移除有权管理的技能。",
           "Delete a skill you manage from the skill list."),
    _point("skill", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # 用户管理
    _point("user", "view", "在资源管理的“用户”页签查看租户成员及其角色和用户组。",
           "See tenant members, their roles, and their groups on the Users tab in Resource Management."),
    _point("user", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # API 密钥
    _point("api_key", "view", "在资源管理的“API Key”页签查看密钥列表、所属账号和使用时间。",
           "See keys, their owners, and usage dates on the API Key tab in Resource Management."),
    _point("api_key", "create", "为接口账号创建 API Key。此权限也允许刷新和撤销密钥。",
           "Create API keys for service accounts. This also allows you to refresh and revoke keys."),
    _point("api_key", "edit", "单独勾选此项无法刷新 API Key。刷新密钥需要“新建”权限。",
           "Selecting Edit alone does not allow key refreshes. Refreshing an API key requires Create."),
    _point("api_key", "delete", "单独勾选此项无法撤销 API Key。撤销密钥需要“新建”权限。",
           "Selecting Delete alone does not allow key revocation. Revoking an API key requires Create."),
    _point("api_key", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # 用户组
    _point("group", "view", "在资源管理的“用户组”页签查看分组和成员，也可在知识库、MCP 和技能设置中选择用户组。",
           "See groups and members on the User Groups tab in Resource Management and select groups in knowledge base, MCP, and skill settings."),
    _point("group", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # 邀请码
    _point("tenant.invite", "view", "启用邀请注册后，在资源管理的“邀请码”页签查看邀请码和使用情况。",
           "When invitations are enabled, see codes and their usage on the Invitation Codes tab in Resource Management."),
    _point("tenant.invite", "create", "生成邀请码，邀请新用户加入本租户。",
           "Generate a code to invite new users to this tenant."),
    _point("tenant.invite", "edit", "调整已有邀请码的有效期、使用次数等设置。",
           "Change an invitation code’s expiration date and usage limit."),
    _point("tenant.invite", "delete", "删除邀请码，停止接受使用该码的新注册。",
           "Delete an invitation code to stop new registrations with that code."),
    _point("tenant.invite", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
    # 标签库
    _point("tag_library", "view", "在资源管理的“标签”页签浏览本租户的资源标签。",
           "Browse this tenant’s resource tags on the Tags tab in Resource Management."),
    _point("tag_library", "create", "在标签库中新建标签，供用户给资源分类。",
           "Create tags that users can apply to organize resources."),
    _point("tag_library", "edit", "修改标签库中已有标签的名称等信息。",
           "Update the name or other details of an existing tag."),
    _point("tag_library", "delete", "从标签库中删除不再使用的标签。",
           "Remove a tag that is no longer needed from the tag library."),
    _point("tag_library", "full_scope", "全选该资源的全部权限（所有动作及全租户范围）。再次点击清空该资源全部权限。",
           "Select every permission of this resource (all actions plus tenant-wide scope). Click again to clear them all."),
)

# Actions that only make sense when the matching view point is also granted.
_VIEW_DEPENDENT_ACTIONS = frozenset({"create", "edit", "delete", "full_scope"})

# Permissions that depend on a different resource being usable. These are the
# hard prerequisites of the corresponding screens: a model has to be usable
# before it can be chosen for an agent, knowledge base or evaluation; a market
# listing has to reference a source agent/MCP/skill the caller can see.
_CROSS_RESOURCE_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "agent:create": ("model:use",),
    "agent:edit": ("model:use",),
    "kb:create": ("model:use",),
    "kb:edit": ("model:use",),
    "evaluation:create": ("model:use",),
    "evaluation:edit": ("model:use",),
    "agent_market:create": ("agent:view",),
    "agent_market:edit": ("agent:view",),
    "mcp_market:create": ("mcp:view",),
    "mcp_market:edit": ("mcp:view",),
    "skill_market:create": ("skill:view",),
    "skill_market:edit": ("skill:view",),
}

PERMISSION_POINT_CODES = frozenset(point.code for point in PERMISSION_POINTS)


def is_valid_permission(code: str) -> bool:
    """Return whether the code is a defined permission point."""
    return (code or "").strip().lower() in PERMISSION_POINT_CODES
