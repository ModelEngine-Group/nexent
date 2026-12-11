# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Project installable Creator resources with credentials removed from card data."""

import json
from typing import Any
from urllib.parse import quote

from contracts.nl2agent_resource_tools import ResourceInstallationOption

from infrastructure.nl2agent_binding_facts import _collapse_whitespace, _flatten_resource_text, _normalize_labels
from infrastructure.resource_denylist import ToolDenylist


def _redact_installation_snapshot(value: Any, *, parent_key: str = "") -> Any:
    """Remove persisted credentials while preserving a serializable form shape."""

    normalized_parent = parent_key.casefold().replace("_", "")
    if isinstance(value, dict):
        secret_object = value.get("isSecret") is True
        is_env_context = normalized_parent in {
            "env",
            "environment",
            "environmentvariables",
        }
        is_header_context = normalized_parent in {
            "headers",
            "customheaders",
        }
        is_field_descriptor = any(
            key in value
            for key in (
                "name",
                "key",
                "value",
                "default",
                "isRequired",
                "isSecret",
            )
        )
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            normalized_key = str(key).casefold().replace("_", "")
            is_secret_key = (
                normalized_key != "issecret"
                and any(
                    marker in normalized_key
                    for marker in ("password", "secret", "token", "apikey")
                )
            ) or normalized_key == "authorization"
            if (
                (is_env_context or is_header_context)
                and not is_field_descriptor
                and not isinstance(item, (dict, list))
            ) or (
                (
                    is_secret_key
                    or is_env_context
                    or is_header_context
                    or secret_object
                )
                and normalized_key
                in {"value", "default", "authorization"}
            ) or is_secret_key and not isinstance(item, (dict, list)):
                redacted[str(key)] = ""
            else:
                redacted[str(key)] = _redact_installation_snapshot(
                    item, parent_key=str(key)
                )
        return redacted
    if isinstance(value, list):
        return [
            _redact_installation_snapshot(item, parent_key=parent_key)
            for item in value
        ]
    if normalized_parent in {"env", "environment", "environmentvariables"}:
        return ""
    return value


def project_installable_catalog(
    official_skills: list[dict], repository_items: list[dict], community_items: list[dict],
) -> list[dict[str, Any]]:
    catalog: list[dict[str, Any]] = []
    for skill in official_skills:
        name = str(skill.get("name") or "").strip()
        if skill.get("status") != "installable" or not name:
            continue
        option = ResourceInstallationOption(
            option_id="official",
            label="Install",
            form_kind="SKILL_CONFIG",
            config=[],
        )
        catalog.append({
            "candidate_ref": f"nexent_official_skill:{quote(name, safe='')}",
            "resource_type": "skill",
            "source": "NEXENT_OFFICIAL_SKILL",
            "name": name,
            "description": _collapse_whitespace(
                str(skill.get("description") or "")
            ),
            "names": [name],
            "labels": [],
            "descriptions": [str(skill.get("description") or "")],
            "interfaces": [],
            "installed": False,
            "quality": 1.0,
            **({"declared_tool_name": skill["declared_tool_name"]} if skill.get("declared_tool_name") else {}),
            **({"declared_tool_names": skill["declared_tool_names"]} if skill.get("declared_tool_names") else {}),
            "form_kind": option.form_kind,
            "config": option.config,
            "installation_options": [option],
            "default_option_id": option.option_id,
        })


    for item in repository_items:
        repository_id = item.get("skill_repository_id") or item.get("id")
        name = str(item.get("name") or "").strip()
        if not isinstance(repository_id, int) or repository_id <= 0 or not name:
            continue
        config = [{
            "name": "target_name",
            "type": "string",
            "required": False,
            "value": "",
            "description": "Optional installed Skill name",
        }]
        option = ResourceInstallationOption(
            option_id="repository",
            label="Install a copy",
            form_kind="SKILL_CONFIG",
            config=config,
        )
        catalog.append({
            "candidate_ref": f"tenant_skill_repository:{repository_id}",
            "resource_type": "skill",
            "source": "TENANT_SKILL_REPOSITORY",
            "name": name,
            "description": _collapse_whitespace(
                str(item.get("description") or "")
            ),
            "names": [name],
            "labels": _normalize_labels(item.get("tags")),
            "descriptions": [
                str(item.get("description") or ""),
                str(item.get("content") or "")[:4000],
            ],
            "interfaces": [],
            "installed": False,
            "quality": 1.0,
            "form_kind": option.form_kind,
            "config": option.config,
            "installation_options": [option],
            "default_option_id": option.option_id,
        })


    for item in community_items:
        market_id = item.get("marketId") or item.get("communityId")
        name = str(item.get("name") or "").strip()
        transport_type = str(item.get("transportType") or "").casefold()
        if not isinstance(market_id, int) or market_id <= 0 or not name:
            continue
        if transport_type == "container":
            if not isinstance(item.get("configJson"), dict):
                continue
            form_kind = "MCP_CONTAINER"
        else:
            server_url = str(item.get("serverUrl") or "").strip()
            if not server_url.lower().startswith(("http://", "https://")):
                continue
            form_kind = "MCP_REMOTE"
        draft = {
            "name": name,
            "description": str(item.get("description") or ""),
            "transportType": transport_type or "url",
            "serverUrl": str(item.get("serverUrl") or ""),
            "authorizationToken": "",
            "customHeaders": "",
            "containerConfigJson": json.dumps(
                _redact_installation_snapshot(item.get("configJson") or {}),
                ensure_ascii=False,
                indent=2,
            ),
            "containerPort": item.get("containerPort"),
            "tags": _normalize_labels(item.get("tags")),
            "version": item.get("version"),
            "registryJson": _redact_installation_snapshot(
                item.get("registryJson") or {}
            ),
            "marketId": market_id,
        }
        option = ResourceInstallationOption(
            option_id="repository",
            label="Install",
            form_kind=form_kind,
            config=draft,
        )
        catalog.append({
            "candidate_ref": f"tenant_mcp_repository:{market_id}",
            "resource_type": "mcp_server",
            "source": "TENANT_MCP_REPOSITORY",
            "name": name,
            "description": _collapse_whitespace(
                str(item.get("description") or "")
            ),
            "names": [name],
            "labels": _normalize_labels(item.get("tags")),
            "descriptions": [
                str(item.get("description") or ""),
                str(item.get("content") or "")[:4000],
            ],
            "interfaces": _flatten_resource_text({
                "server": item.get("serverUrl"),
                "config": item.get("configJson"),
                "registry": item.get("registryJson"),
            }),
            "installed": False,
            "quality": 1.0,
            "form_kind": option.form_kind,
            "config": option.config,
            "installation_options": [option],
            "default_option_id": option.option_id,
        })
    return catalog


def filter_installable_catalog(catalog: list[dict], policy: ToolDenylist) -> list[dict]:
    return [item for item in catalog if not (
        item["resource_type"] == "skill" and policy.blocks_skill(item["name"])
        or item["resource_type"] == "mcp_server" and policy.blocks_mcp(item["name"])
    )]
