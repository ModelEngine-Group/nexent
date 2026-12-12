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
        if self.action == "full_scope":
            dependencies.append(f"{self.resource_key}:edit")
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
    _point("model", "view", "在模型管理页查看模型配置",
           "See model configuration on the model management page"),
    _point("model", "use", "在对话、智能体和知识库中选择并使用模型",
           "Select and use models in conversations, agents, and knowledge bases"),
    _point("model", "create", "新建模型", "Create models"),
    _point("model", "edit", "修改模型的配置", "Change model configuration"),
    _point("model", "delete", "删除模型", "Delete models"),
    _point("model", "full_scope", "查看本租户内的全部模型，使用模型时不受模型授权的限制",
           "View every model in the tenant and use models without model grant limits"),
    # 知识库
    _point("kb", "view", "在知识库列表里看到知识库，进入详情页查看文档和分片，在对话中检索它",
           "See knowledge bases in the list, open one to view its documents and chunks, and use it in conversations"),
    _point("kb", "create", "新建知识库", "Create knowledge bases"),
    _point("kb", "edit", "修改知识库的设置、上传和删除文档、调整分片",
           "Change knowledge base settings, upload or delete documents, and manage chunks"),
    _point("kb", "delete", "删除知识库", "Delete knowledge bases"),
    _point("kb", "full_scope", "查看和修改本租户内别人创建的知识库（个人知识库除外）",
           "View and modify knowledge bases created by others in the tenant, except personal knowledge bases"),
    # AIDP 知识库
    _point("aidp_kb", "view", "在知识库列表里看到 AIDP 知识库，查看文件和目录",
           "See AIDP knowledge bases and browse their files and folders"),
    _point("aidp_kb", "create", "新建 AIDP 知识库", "Create AIDP knowledge bases"),
    _point("aidp_kb", "edit", "修改 AIDP 知识库的设置、上传和删除文件",
           "Change AIDP knowledge base settings and manage files"),
    _point("aidp_kb", "delete", "删除 AIDP 知识库", "Delete AIDP knowledge bases"),
    _point("aidp_kb", "full_scope", "查看和修改本租户内别人创建的 AIDP 知识库（个人知识库除外）",
           "View and modify AIDP knowledge bases created by others in the tenant, except personal knowledge bases"),
    _point("aidp_ontology", "view", "浏览本体库及其绑定信息", "Browse ontology domains and their bindings"),
    _point("aidp_ontology", "create", "新建本体域", "Create ontology domains"),
    _point("aidp_ontology", "edit", "修改本体域，维护实体、关系、元数据和规则，导入和导出定义",
           "Edit ontology domains, maintain entities, relationships, metadata and rules, and import or export definitions"),
    _point("aidp_ontology", "delete", "删除本体域", "Delete ontology domains"),
    # 智能体
    _point("agent", "view", "查看智能体列表和详情，使用别人分享的智能体",
           "See agents and use agents shared with you"),
    _point("agent", "create", "新建智能体", "Create agents"),
    _point("agent", "edit", "修改智能体的配置", "Change agent configuration"),
    _point("agent", "delete", "删除智能体", "Delete agents"),
    _point("agent", "full_scope", "查看和修改本租户内别人创建的智能体",
           "View and modify agents created by others in the tenant"),
    # 记忆
    _point("mem.tenant", "view", "查看记忆配置和记忆内容", "View memory configuration and content"),
    _point("mem.tenant", "create", "新建记忆", "Create memories"),
    _point("mem.tenant", "edit", "修改记忆配置和记忆内容", "Change memory configuration and content"),
    _point("mem.tenant", "delete", "删除记忆", "Delete memories"),
    # 评测
    _point("evaluation", "view", "查看评测", "View evaluations"),
    _point("evaluation", "create", "新建评测", "Create evaluations"),
    _point("evaluation", "edit", "修改评测", "Change evaluations"),
    _point("evaluation", "delete", "删除评测", "Delete evaluations"),
    _point("evaluation", "full_scope", "查看和修改本租户内别人创建的评测",
           "View and modify evaluations created by others in the tenant"),
    # 智能体市场管理
    _point("agent_market", "view", "查看上架记录", "View listings"),
    _point("agent_market", "create", "新建上架记录", "Create listings"),
    _point("agent_market", "edit", "修改上架记录", "Change listings"),
    _point("agent_market", "delete", "删除上架记录", "Delete listings"),
    _point("agent_market", "audit", "审核上架记录", "Review listings"),
    _point("agent_market", "full_scope", "查看和修改本租户内的全部上架记录",
           "View and modify all listings in the tenant"),
    # MCP 市场管理
    _point("mcp_market", "view", "查看上架记录", "View listings"),
    _point("mcp_market", "create", "新建上架记录", "Create listings"),
    _point("mcp_market", "edit", "修改上架记录", "Change listings"),
    _point("mcp_market", "delete", "删除上架记录", "Delete listings"),
    _point("mcp_market", "audit", "审核上架记录", "Review listings"),
    _point("mcp_market", "full_scope", "查看和修改本租户内的全部上架记录",
           "View and modify all listings in the tenant"),
    # MCP 服务管理
    _point("mcp", "view", "查看 MCP 服务及其工具", "See MCP services and their tools"),
    _point("mcp", "create", "新建 MCP 服务", "Create MCP services"),
    _point("mcp", "edit", "修改 MCP 服务", "Change MCP services"),
    _point("mcp", "delete", "删除 MCP 服务", "Delete MCP services"),
    _point("mcp", "full_scope", "查看和修改本租户内别人创建的 MCP 服务",
           "View and modify MCP services created by others in the tenant"),
    # 技能市场管理
    _point("skill_market", "view", "查看上架记录", "View listings"),
    _point("skill_market", "create", "新建上架记录", "Create listings"),
    _point("skill_market", "edit", "修改上架记录", "Change listings"),
    _point("skill_market", "delete", "删除上架记录", "Delete listings"),
    _point("skill_market", "audit", "审核上架记录", "Review listings"),
    _point("skill_market", "full_scope", "查看和修改本租户内的全部上架记录",
           "View and modify all listings in the tenant"),
    # 技能管理
    _point("skill", "view", "查看技能", "See skills"),
    _point("skill", "create", "新建技能", "Create skills"),
    _point("skill", "edit", "修改技能", "Change skills"),
    _point("skill", "delete", "删除技能", "Delete skills"),
    _point("skill", "full_scope", "查看和修改本租户内别人创建的技能",
           "View and modify skills created by others in the tenant"),
    # 用户管理
    _point("user", "view", "查看用户列表", "See the user list"),
    # API 密钥
    _point("api_key", "view", "查看 API 密钥", "See API keys"),
    _point("api_key", "create", "新建 API 密钥", "Create API keys"),
    _point("api_key", "edit", "修改 API 密钥", "Change API keys"),
    _point("api_key", "delete", "删除 API 密钥", "Delete API keys"),
    # 用户组
    _point("group", "view", "查看用户组和成员", "See user groups and their members"),
    # 邀请码
    _point("tenant.invite", "view", "查看邀请码", "See invitation codes"),
    _point("tenant.invite", "create", "新建邀请码", "Create invitation codes"),
    _point("tenant.invite", "edit", "修改邀请码", "Change invitation codes"),
    _point("tenant.invite", "delete", "删除邀请码", "Delete invitation codes"),
    # 标签库
    _point("tag_library", "view", "查看标签", "See tags"),
    _point("tag_library", "create", "新建标签", "Create tags"),
    _point("tag_library", "edit", "修改标签", "Change tags"),
    _point("tag_library", "delete", "删除标签", "Delete tags"),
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
    "aidp_kb:create": ("model:use",),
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
