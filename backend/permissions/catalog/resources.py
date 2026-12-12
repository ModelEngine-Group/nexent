# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Left menus and the resource types they expose in the role editor.

A menu is one row of the left navigation. A resource type is one block of
permission points inside a menu; menus with several blocks show them as
indented rows in the role editor. ``fixed`` menus are always visible to every
role and only their permission points can be selected.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PermissionMenu:
    key: str
    name_zh: str
    name_en: str
    route: str
    fixed: bool = False


@dataclass(frozen=True)
class PermissionResourceType:
    key: str
    menu_key: str
    name_zh: str
    name_en: str
    description_zh: str
    description_en: str
    aidp_only: bool = False


# Order follows the left navigation.
MENUS: tuple[PermissionMenu, ...] = (
    PermissionMenu(key="model", name_zh="模型配置", name_en="Model Settings", route="/models"),
    PermissionMenu(key="kb", name_zh="知识库配置", name_en="Knowledge Base", route="/knowledges"),
    PermissionMenu(key="ontology", name_zh="本体库", name_en="Ontology", route="/knowledges/ontology"),
    PermissionMenu(key="agent", name_zh="智能体配置", name_en="Agent Settings", route="/agents"),
    PermissionMenu(key="memory", name_zh="记忆配置", name_en="Memory", route="/memory", fixed=True),
    PermissionMenu(key="evaluation", name_zh="智能体评估", name_en="Evaluation", route="/evaluation"),
    PermissionMenu(key="repository", name_zh="资源仓库", name_en="Resource Repository", route="/resource-space"),
    PermissionMenu(key="resource", name_zh="资源管理", name_en="Resource Management", route="/resource-manage"),
)

# Order inside 资源管理 follows its tabs: users, API keys, groups, invitations, tags.
RESOURCE_TYPES: tuple[PermissionResourceType, ...] = (
    PermissionResourceType(
        key="model",
        menu_key="model",
        name_zh="模型管理",
        name_en="Model Management",
        description_zh="接入的模型，用户在选择模型时使用",
        description_en="Connected models available when selecting a model",
    ),
    PermissionResourceType(
        key="kb",
        menu_key="kb",
        name_zh="知识库",
        name_en="Knowledge Base",
        description_zh="本地知识库，在对话和智能体里使用",
        description_en="Local knowledge bases used in conversations and agents",
    ),
    PermissionResourceType(
        key="aidp_kb",
        menu_key="kb",
        name_zh="AIDP 知识库",
        name_en="AIDP Knowledge Base",
        description_zh="对接 AIDP 的知识库",
        description_en="Knowledge bases served by AIDP",
        aidp_only=True,
    ),
    PermissionResourceType(
        key="aidp_ontology",
        menu_key="ontology",
        name_zh="本体库",
        name_en="Ontology",
        description_zh="AIDP 本体域、实体、关系、元数据和规则",
        description_en="AIDP domains, entities, relationships, metadata and rules",
        aidp_only=True,
    ),
    PermissionResourceType(
        key="agent",
        menu_key="agent",
        name_zh="智能体",
        name_en="Agent",
        description_zh="智能体开发和智能体空间里的智能体",
        description_en="Agents in development and the agent space",
    ),
    PermissionResourceType(
        key="mem.tenant",
        menu_key="memory",
        name_zh="记忆",
        name_en="Memory",
        description_zh="租户级的记忆配置和使用",
        description_en="Tenant-level memory configuration and usage",
    ),
    PermissionResourceType(
        key="evaluation",
        menu_key="evaluation",
        name_zh="评测",
        name_en="Evaluation",
        description_zh="评测数据集、评测器和评测任务",
        description_en="Evaluation datasets, evaluators and tasks",
    ),
    PermissionResourceType(
        key="agent_market",
        menu_key="repository",
        name_zh="智能体市场管理",
        name_en="Agent Market Management",
        description_zh="管理智能体市场里的上架记录",
        description_en="Manage agent market listings",
    ),
    PermissionResourceType(
        key="mcp_market",
        menu_key="repository",
        name_zh="MCP 市场管理",
        name_en="MCP Market Management",
        description_zh="管理 MCP 市场里的上架记录",
        description_en="Manage MCP market listings",
    ),
    PermissionResourceType(
        key="mcp",
        menu_key="repository",
        name_zh="MCP 服务管理",
        name_en="MCP Service Management",
        description_zh="接入的 MCP 服务",
        description_en="Connected MCP services",
    ),
    PermissionResourceType(
        key="skill_market",
        menu_key="repository",
        name_zh="技能市场管理",
        name_en="Skill Market Management",
        description_zh="管理技能市场里的上架记录",
        description_en="Manage skill market listings",
    ),
    PermissionResourceType(
        key="skill",
        menu_key="repository",
        name_zh="技能管理",
        name_en="Skill Management",
        description_zh="接入和上传的技能",
        description_en="Connected and uploaded skills",
    ),
    PermissionResourceType(
        key="user",
        menu_key="resource",
        name_zh="用户管理",
        name_en="User Management",
        description_zh="租户里的用户",
        description_en="Users in the tenant",
    ),
    PermissionResourceType(
        key="api_key",
        menu_key="resource",
        name_zh="API 密钥",
        name_en="API Keys",
        description_zh="虚拟接口账户和密钥",
        description_en="Virtual API accounts and keys",
    ),
    PermissionResourceType(
        key="group",
        menu_key="resource",
        name_zh="用户组",
        name_en="User Group",
        description_zh="租户里的用户组",
        description_en="User groups in the tenant",
    ),
    PermissionResourceType(
        key="tenant.invite",
        menu_key="resource",
        name_zh="邀请码",
        name_en="Invitation Code",
        description_zh="注册用的邀请码",
        description_en="Invitation codes used for registration",
    ),
    PermissionResourceType(
        key="tag_library",
        menu_key="resource",
        name_zh="标签库",
        name_en="Tag Library",
        description_zh="资源的标签",
        description_en="Tags used by resources",
    ),
)

RESOURCE_TYPE_BY_KEY = {resource.key: resource for resource in RESOURCE_TYPES}
MENU_BY_KEY = {menu.key: menu for menu in MENUS}
