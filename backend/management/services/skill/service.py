# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Skill management service."""

import io
import logging
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import zipfile
from typing import Any, Dict, List, Optional, Union

import yaml

from contracts.constants.environment import ROOT_DIR
from infrastructure.knowledge_tool_parameters import knowledge_skill_tool_name, skill_knowledge_params
from infrastructure.rdb.client import get_db_session
from tools.skill.execution import read_skill_directory
from tools.skill.local_config import overlay_skill_config_files
from infrastructure.system_configuration.runtime import get_config_snapshot
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, ForbiddenError, ResourceBindingError, SkillException, ValidationError
from infrastructure.rdb.account_access import get_user_role_by_tenant
from infrastructure.skill_access import resolve_skill_grants, skill_grant_items, skill_permission_from_grant
from management.db.skill import repository as skill_db
from management.services.skill.local_config import SkillConfigPaths
from tools.skill.cache import skill_yaml_cache
from management.services.skill.official_archive import invalid_official_skill_manifest, resolve_official_skill_tool
from nexent.skills import SkillManager
from nexent.skills.skill_loader import SkillLoader
from nexent.skills.text_codec import DecodedSkillFile, decode_skill_text
from nexent.skills.upload import normalize_skill_upload
from permission.authorization.grants import GrantScope

logger = logging.getLogger(__name__)
# Request fields that describe grants. They reach the grant table through the
# grant writer and are never written to the skill row as they come in.
_GRANT_FIELDS = ("grant", "group_ids", "ingroup_permission")


from management.services.skill.files import (
    SkillArchiveOperations,
    UnsupportedSkillFilePreview,
    _decode_zip_member_name,
    _is_obviously_binary,
    _local_skill_config_yaml_path,
    _local_skill_schema_yaml_path,
    _normalize_zip_entry_path,
    _preview_status_from_path,
    _probe_skill_file_preview_statuses,
    _read_zip_member,
    _remove_local_skill_config_yaml,
    _replace_skill_frontmatter_name,
    _resolve_local_skill_path,
    _skill_file_preview_status,
    _write_skill_params_to_local_config_yaml,
    _zip_file_list,
    _zip_members,
    get_skill_manager,
)
from tools.skill.configuration import (
    _apply_inline_comment_to_scalar,
    _comment_from_map_block_header,
    _comment_text_from_token,
    _commented_tree_to_plain,
    _flatten_ca_comment_to_text,
    _is_before_next_sibling_comment_token,
    _params_dict_to_storable,
    _parse_skill_params_from_config_bytes,
    _parse_skill_schema_from_yaml_bytes,
    _parse_yaml_fallback_pyyaml,
    _parse_yaml_ruamel_plain,
    _parse_yaml_with_ruamel_merge_eol_comments,
    _ruamel_tree_to_plain,
    _tooltip_for_commented_map_key,
    _tooltip_for_commented_seq_index,
    _tuple_slot2,
)
from management.services.skill.params import (
    _ast_literal_eval,
    _extract_arg_from_add_argument,
    _find_zip_member_config_yaml,
    _find_zip_member_schema_yaml,
    _get_skill_inputs_from_code,
    _get_skill_inputs_from_zip,
    _get_type_name,
    _is_add_argument_call,
    _read_params_from_zip_config_yaml,
    _read_schema_yaml_from_zip,
)
from management.db.repository.transactions import repository_unit_of_work
from management.services.skill.permission import (
    _can_manage_skill_access,
    _require_editable_skill,
    _resolve_skill_access_update,
    skill_access,
)
from permission.authorization.workbench_skills import _to_group_id_set, can_view_skill, resolve_skill_permission

__all__ = (
    "UnsupportedSkillFilePreview",
    "_decode_zip_member_name",
    "_zip_members",
    "_zip_file_list",
    "_read_zip_member",
    "_is_obviously_binary",
    "_skill_file_preview_status",
    "_replace_skill_frontmatter_name",
    "_can_manage_skill_access",
    "_require_editable_skill",
    "_resolve_skill_access_update",
    "_normalize_zip_entry_path",
    "_find_zip_member_config_yaml",
    "_params_dict_to_storable",
    "_comment_text_from_token",
    "_tuple_slot2",
    "_is_before_next_sibling_comment_token",
    "_flatten_ca_comment_to_text",
    "_comment_from_map_block_header",
    "_tooltip_for_commented_map_key",
    "_tooltip_for_commented_seq_index",
    "_apply_inline_comment_to_scalar",
    "_commented_tree_to_plain",
    "_ruamel_tree_to_plain",
    "_parse_yaml_ruamel_plain",
    "_parse_yaml_with_ruamel_merge_eol_comments",
    "_get_skill_inputs_from_code",
    "_is_add_argument_call",
    "_extract_arg_from_add_argument",
    "_get_type_name",
    "_ast_literal_eval",
    "_parse_yaml_fallback_pyyaml",
    "_parse_skill_params_from_config_bytes",
    "_parse_skill_schema_from_yaml_bytes",
    "_read_params_from_zip_config_yaml",
    "_find_zip_member_schema_yaml",
    "_read_schema_yaml_from_zip",
    "_get_skill_inputs_from_zip",
    "_local_skill_config_yaml_path",
    "_local_skill_schema_yaml_path",
    "_resolve_local_skill_path",
    "_write_skill_params_to_local_config_yaml",
    "_remove_local_skill_config_yaml",
    "get_skill_manager",
)


class SkillService(SkillArchiveOperations):
    """Skill management service for backend operations."""

    def __init__(
        self,
        skill_manager: Optional[SkillManager] = None,
        tenant_id: Optional[str] = None,
    ):
        """Initialize SkillService.

        Args:
            skill_manager: Optional SkillManager instance, uses tenant-aware global if not provided
            tenant_id: Tenant ID for skill isolation. Required when no skill_manager is provided.
        """
        self.tenant_id = tenant_id
        self.skill_manager = skill_manager or get_skill_manager()

    def _local_skills_dir(self, tenant_id: Optional[str] = None) -> str:
        """Resolve the local directory for an explicit or service-bound tenant."""
        effective_tenant_id = tenant_id if tenant_id is not None else self.tenant_id
        return self.skill_manager.resolve_tenant_dir(tenant_id=effective_tenant_id)

    def _resolve_local_skills_dir_for_overlay(self) -> Optional[str]:
        """Directory where skill folders live: ``SKILLS_PATH``, else ``ROOT_DIR/skills`` if present."""
        d = self._local_skills_dir()
        if d:
            return str(d).rstrip(os.sep) or None
        if ROOT_DIR:
            candidate = os.path.join(ROOT_DIR, "skills")
            if os.path.isdir(candidate):
                return candidate
        return None

    def _enrich_configs_from_yaml(
        self, skill: Dict[str, Any], *, path_context: SkillConfigPaths | None = None
    ) -> Dict[str, Any]:
        """Read local config files and overlay onto skill.

        config/config.yaml → config_values (runtime defaults dict)
        config/schema.yaml → config_schemas (parameter metadata list)

        Skills without a local directory use their database configuration.
        For local Skills, a missing YAML file clears the corresponding field.
        """
        out = dict(skill)
        if out.get("config_source") == "tool":
            from management.services.skill.shared_tool import project_skill_config

            try:
                return {**out, **project_skill_config(out, out["tenant_id"])}
            except ResourceBindingError:
                return {**out, "config_schemas": [], "config_values": {}}
        local_dir = path_context.local_dir if path_context is not None else self._resolve_local_skills_dir_for_overlay()
        if not local_dir:
            return out
        name = out.get("name")
        if not name:
            return out
        if path_context is not None:
            files = path_context.files_for(name)
        else:
            config_path = _local_skill_config_yaml_path(name, local_dir)
            schema_path = _local_skill_schema_yaml_path(name, local_dir)
            files = [(path, os.path.isfile(path)) for path in (config_path, schema_path)]
        return overlay_skill_config_files(
            out, files, cache=skill_yaml_cache, parse_config=_parse_skill_params_from_config_bytes,
            parse_schema=_parse_skill_schema_from_yaml_bytes, logger=logger,
        )

    def list_skills(
        self, tenant_id: Optional[str] = None, *, include_content: bool = True, for_mount: bool = False
    ) -> List[Dict[str, Any]]:
        """List all skills for a tenant.

        Args:
            tenant_id: Tenant ID for filtering skills. Uses instance tenant_id if not provided.
            include_content: Include bodies for existing internal callers unless explicitly disabled.
            for_mount: Omit Skill content and tool relations while retaining configuration metadata.

        Returns:
            List of skill info dicts
        """
        return self._list_skills(tenant_id, include_content=include_content, for_mount=for_mount)

    def _list_skills(
        self,
        tenant_id: str | None,
        *,
        include_content: bool = True,
        for_mount: bool = False,
    ) -> list[dict[str, Any]]:
        """List the skills of a tenant before fetching local configuration."""
        effective_tenant_id = tenant_id or self.tenant_id
        if not effective_tenant_id:
            raise SkillException("tenant_id is required")
        try:
            if for_mount:
                skills = skill_db.list_skill_mount_summaries(effective_tenant_id)
            else:
                skills = skill_db.list_skills(effective_tenant_id, include_content=include_content)
            if not skills:
                return []
            path_context = SkillConfigPaths(self._resolve_local_skills_dir_for_overlay())
            enriched = [self._enrich_configs_from_yaml(s, path_context=path_context) for s in skills]
            return enriched
        except Exception as e:
            logger.error(f"Error listing skills: {e}")
            raise SkillException(f"Failed to list skills: {str(e)}") from e

    def list_visible_skills(
        self,
        *,
        tenant_id: Optional[str] = None,
        user_id: str,
        include_content: bool = True,
        for_mount: bool = False,
    ) -> List[Dict[str, Any]]:
        """List skills visible to a user and attach the resolved permission.

        Visibility comes from the unified grant table. The whole list is
        resolved with one grant query before any skill is enriched, and a
        failing grant lookup fails closed.
        """
        effective_tenant_id = tenant_id or self.tenant_id
        if not effective_tenant_id:
            raise SkillException("tenant_id is required")
        try:
            user_role = get_user_role_by_tenant(user_id=user_id, tenant_id=effective_tenant_id)
            if for_mount:
                skills = skill_db.list_skill_mount_summaries(effective_tenant_id)
            else:
                skills = skill_db.list_skills(
                    effective_tenant_id, include_tool_ids=False, include_content=include_content
                )
            grants = resolve_skill_grants(skills, user_id=user_id, user_role=user_role)
            visible_skills = [skill for skill in skills if skill.get("skill_id") in grants]
            if not for_mount:
                tool_ids = skill_db.get_tool_ids_by_skill_ids([skill["skill_id"] for skill in visible_skills])
                visible_skills = [
                    dict(skill, tool_ids=tool_ids.get(skill["skill_id"], [])) for skill in visible_skills
                ]
            for skill in visible_skills:
                skill["permission"] = skill_permission_from_grant(grants[skill["skill_id"]])
            if not visible_skills:
                return []
            path_context = SkillConfigPaths(self._resolve_local_skills_dir_for_overlay())
            return [self._enrich_configs_from_yaml(s, path_context=path_context) for s in visible_skills]
        except Exception as e:
            logger.error(f"Error listing skills: {e}")
            raise SkillException(f"Failed to list skills: {str(e)}") from e

    def list_visible_skill_permission_summaries(
        self,
        *,
        tenant_id: Optional[str] = None,
        user_id: str,
    ) -> List[Dict[str, Any]]:
        """List lightweight visible-skill fields used by repository counts."""
        effective_tenant_id = tenant_id or self.tenant_id
        if not effective_tenant_id:
            raise SkillException("tenant_id is required")
        try:
            user_role = get_user_role_by_tenant(user_id=user_id, tenant_id=effective_tenant_id)
            summaries = skill_db.list_skill_permission_summaries(effective_tenant_id)
            grants = resolve_skill_grants(summaries, user_id=user_id, user_role=user_role)
            return [skill for skill in summaries if skill.get("skill_id") in grants]
        except Exception as e:
            logger.error(f"Error listing skill summaries: {e}")
            raise SkillException(f"Failed to list skills: {str(e)}") from e

    def _require_tenant_id(self, tenant_id: Optional[str]) -> str:
        effective = tenant_id or self.tenant_id
        if not effective:
            raise SkillException("tenant_id is required")
        return effective

    def get_skill(
        self, skill_name: str, tenant_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Get a named skill with the shared configuration overlay."""
        return self._get_skill(skill_name, tenant_id=tenant_id)

    def get_skill_by_id(
        self, skill_id: int, tenant_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Get a skill ID with the shared configuration overlay."""
        return self._get_skill(skill_id, tenant_id=tenant_id, by_id=True)

    def get_skill_visibility_metadata(self, skill_name: str) -> Optional[Dict[str, Any]]:
        """Read the skill identity, creator and source for file tree access."""
        tenant_id = self._require_tenant_id(None)
        try:
            return skill_db.get_skill_visibility_metadata(skill_name, tenant_id)
        except Exception as exc:
            logger.error("Error getting skill visibility for %s: %s", skill_name, exc)
            raise SkillException(f"Failed to get skill: {exc}") from exc

    def _get_skill(self, identifier, *, tenant_id: Optional[str], by_id: bool = False):
        tenant_id = self._require_tenant_id(tenant_id)
        try:
            lookup = skill_db.get_skill_by_id if by_id else skill_db.get_skill_by_name
            skill = lookup(identifier, tenant_id)
            return self._enrich_configs_from_yaml(skill) if skill else None
        except Exception as exc:
            logger.error("Error getting skill %s: %s", identifier, exc)
            raise SkillException(f"Failed to get skill: {exc}") from exc

    def create_skill(self, skill_data, tenant_id=None, user_id=None, *, grant_items=None, defer_version=False):
        tenant = self._require_tenant_id(tenant_id)
        if defer_version or not user_id:
            return self._create_skill(skill_data, tenant, user_id, grant_items=grant_items)
        from management.services.skill.versions import save_catalog

        return save_catalog(
            self, tenant, user_id,
            lambda: self._create_skill(skill_data, tenant, user_id, grant_items=grant_items),
        )

    def _create_skill(
        self,
        skill_data: Dict[str, Any],
        tenant_id: Optional[str] = None,
        user_id: Optional[str] = None,
        *,
        grant_items: list | GrantScope | None = None,
    ) -> Dict[str, Any]:
        """Create a new skill for a tenant.

        A new skill gets no grant unless the request states one, so it is
        visible to its creator and to full-scope roles only.

        Args:
            skill_data: Skill data including name, description, content, etc.
                Its ``grant`` field, or the legacy ``group_ids`` and
                ``ingroup_permission`` fields, state the initial grants.
            tenant_id: Tenant ID for skill isolation. Uses instance tenant_id if not provided.
            user_id: User ID of the creator
            grant_items: ``(group_id, action)`` pairs that override the grants
                stated in ``skill_data``

        Returns:
            Created skill dict

        Raises:
            SkillException: If skill already exists locally or in database (409)
        """
        effective_tenant_id = tenant_id or self.tenant_id
        if not effective_tenant_id:
            raise SkillException("tenant_id is required")

        skill_name = skill_data.get("name")
        if not skill_name:
            raise SkillException("Skill name is required")

        # Check if skill already exists in database
        existing = skill_db.get_skill_by_name(skill_name, effective_tenant_id)
        if existing:
            raise SkillException(f"Skill '{skill_name}' already exists")

        # Check if skill directory already exists locally
        resolved = self._resolve_local_skills_dir_for_overlay()
        if resolved:
            local_skill_dir = _resolve_local_skill_path(resolved, skill_name)
            if os.path.exists(local_skill_dir):
                raise SkillException(f"Skill '{skill_name}' already exists locally")

        # Set created_by and updated_by if user_id is provided
        if user_id:
            skill_data["created_by"] = user_id
            skill_data["updated_by"] = user_id
        if grant_items is None:
            grant_items = skill_grant_items(skill_data) or []

        try:
            # Create database record first, together with its grants
            result = skill_db.create_skill(
                skill_data, effective_tenant_id, grant_items=grant_items
            )

            # Create local skill file (SKILL.md)
            self.skill_manager.save_skill(skill_data, tenant_id=effective_tenant_id)

            # Mirror DB config_schemas to config/config.yaml when present (same layout as ZIP uploads).
            if (
                self.skill_manager.base_skills_dir
                and skill_data.get("config_schemas") is not None
            ):
                try:
                    _write_skill_params_to_local_config_yaml(
                        skill_name,
                        _params_dict_to_storable(skill_data["config_schemas"]),
                        self._local_skills_dir(effective_tenant_id),
                    )
                except Exception as exc:
                    logger.warning(
                        "Local config/config.yaml write failed after create for %s: %s",
                        skill_name,
                        exc,
                    )

            logger.info(f"Created skill '{skill_name}' with local files")
            return self._enrich_configs_from_yaml(result)
        except (AppException, ValidationError):
            # A grant the grant service refuses keeps its validation answer.
            raise
        except SkillException:
            raise
        except Exception as e:
            logger.error(f"Error creating skill: {e}")
            raise SkillException(f"Failed to create skill: {str(e)}") from e

    def create_skill_from_file(
        self,
        file_content: Union[bytes, str, io.BytesIO],
        skill_name: Optional[str] = None,
        file_type: str = "auto",
        source: str = "custom",
        tenant_id: Optional[str] = None,
        user_id: Optional[str] = None,
        grant_items: list | GrantScope | None = None,
        *,
        bundle_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create from MD or ZIP using the shared upload pipeline.

        ``grant_items`` states the initial grants as ``(group_id, action)``
        pairs; without it the new skill gets no grant.
        """
        content, kind = normalize_skill_upload(file_content, file_type)
        return self._save_skill_upload(
            content,
            skill_name,
            kind,
            tenant_id=tenant_id or self.tenant_id,
            user_id=user_id,
            source=source,
            bundle_name=bundle_name,
            grant_items=grant_items,
        )

    def _save_skill_upload(
        self,
        content: bytes,
        skill_name: Optional[str],
        kind: str,
        *,
        tenant_id: Optional[str],
        user_id: Optional[str],
        source: str = "custom",
        update: bool = False,
        skip_duplicate_check: bool = False,
        grant_items: list | GrantScope | None = None,
        rewrite_name: bool = False,
        source_repository_id: Optional[int] = None,
        existing_official_config: Optional[Dict[str, Any]] = None,
        bundle_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Share parsing and persistence while keeping operation-specific policies."""
        limit_mb = get_config_snapshot().get("MAX_SKILL_UPLOAD_SIZE_MB")
        limit_bytes = limit_mb * 1024 * 1024
        if len(content) > limit_bytes:
            raise AppException(
                ErrorCode.FILE_TOO_LARGE,
                f"Skill upload exceeds the maximum size of {limit_mb} MB",
                details={
                    "resource": "skill_upload",
                    "limit_mb": limit_mb,
                    "limit_bytes": limit_bytes,
                    "actual_bytes": len(content),
                },
            )

        is_zip = kind == "zip"
        manifest_path = original_root = config_member = None
        text = None
        name = skill_name
        if is_zip:
            try:
                with zipfile.ZipFile(io.BytesIO(content)) as archive:
                    files = _zip_file_list(archive)
                    manifests = [
                        path
                        for path in files
                        if not path.endswith("/")
                        and (
                            path.replace("\\", "/").lower().endswith("skill.md")
                            if update
                            else path.replace("\\", "/").split("/")[-1].lower()
                            == "skill.md"
                        )
                    ]
                    if bundle_name is not None:
                        expected = f"{bundle_name}/SKILL.md"
                        manifests = [path for path in manifests if path.replace("\\", "/") == expected]
                        if len(manifests) != 1:
                            raise invalid_official_skill_manifest(bundle_name)
                    elif update:
                        manifests = [
                            path for path in manifests if "/" in path.replace("\\", "/")
                        ]
                    else:
                        manifests.sort(key=lambda path: "/" in path.replace("\\", "/"))
                    if manifests:
                        manifest_path = manifests[0]
                        parts = manifest_path.replace("\\", "/").split("/")
                        original_root = parts[0] if len(parts) >= 2 else None
                        raw = _read_zip_member(archive, manifest_path)
                        if existing_official_config is not None:
                            config_member = _find_zip_member_config_yaml(files, preferred_skill_root=original_root)
                        text = (
                            raw.decode("utf-8")
                            if rewrite_name
                            else str(decode_skill_text(raw))
                        )
            except (zipfile.BadZipFile, UnicodeDecodeError) as exc:
                if bundle_name is not None:
                    raise invalid_official_skill_manifest(bundle_name) from exc
                if update or isinstance(exc, UnicodeDecodeError):
                    raise
                raise SkillException("Invalid ZIP archive")
            if not update and manifest_path is None:
                raise SkillException("SKILL.md not found in ZIP archive")
            name = skill_name or original_root
            if not name:
                raise SkillException("Skill name is required")
            if (
                not update
                and not skip_duplicate_check
                and skill_db.get_skill_by_name(name, tenant_id)
            ):
                raise SkillException(f"Skill '{name}' already exists")
        else:
            text = (
                content.decode("utf-8") if update else str(decode_skill_text(content))
            )

        parsed = None
        if text or (text is not None and not update):
            try:
                parsed = SkillLoader.parse(text)
            except ValueError as exc:
                if bundle_name is not None:
                    raise invalid_official_skill_manifest(bundle_name) from exc
                if update and is_zip:
                    logger.warning("Could not parse SKILL.md from ZIP: %s", exc)
                else:
                    label = (
                        "Invalid SKILL.md in ZIP"
                        if is_zip
                        else "Invalid SKILL.md format"
                    )
                    raise SkillException(f"{label}: {exc}") from exc
        elif not is_zip:
            try:
                parsed = SkillLoader.parse(text or "")
            except ValueError as exc:
                raise SkillException(f"Invalid SKILL.md format: {exc}") from exc

        name = name or (parsed or {}).get("name")
        if not name:
            raise SkillException("Skill name is required")
        if not update:
            local_dir = self._resolve_local_skills_dir_for_overlay()
            if local_dir:
                _resolve_local_skill_path(local_dir, name)
            if (
                not is_zip
                and not skip_duplicate_check
                and skill_db.get_skill_by_name(name, tenant_id)
            ):
                raise SkillException(f"Skill '{name}' already exists")

        allowed_tools = (parsed or {}).get("allowed_tools", [])
        official_tool_ids = None
        if bundle_name is not None:
            if not is_zip or not tenant_id or name != bundle_name:
                raise invalid_official_skill_manifest(bundle_name)
            official_tool_ids = resolve_official_skill_tool(bundle_name, parsed or {}, tenant_id)

        data = {}
        if parsed is not None:
            data = {
                "description": parsed.get("description", ""),
                "content": parsed.get("content", ""),
                "tags": parsed.get("tags", []),
                "tool_ids": official_tool_ids if official_tool_ids is not None else (
                    skill_db.get_tool_ids_by_names(allowed_tools, tenant_id) if allowed_tools else []
                ),
            }
        if is_zip:
            root = original_root or name
            if not update or existing_official_config is not None:
                schema = _read_schema_yaml_from_zip(content, root)
                inputs = _get_skill_inputs_from_zip(content, preferred_skill_root=root)
                if schema or inputs:
                    data["config_schemas"] = schema or inputs
            params = _read_params_from_zip_config_yaml(
                content, preferred_skill_root=root
            )
            if params is not None:
                data["config_values"] = params
            if existing_official_config is not None:
                fields = {item["name"] for item in data.get("config_schemas", [])}
                saved = skill_knowledge_params(name, existing_official_config, fields)
                data["config_values"] = {
                    **(params or {}), **{key: value for key, value in saved.items() if key in fields},
                }

        if bundle_name is not None:
            data.update({"name": name, "source": "official"})
            if not update:
                data.update({"created_by": user_id, "updated_by": user_id})
            return self._save_official_archive(
                content, original_root, data, tenant_id, user_id, update,
            )

        def persist():
            if update:
                result = skill_db.update_skill(
                    name, data, tenant_id, updated_by=user_id or None
                )
                self._delete_local_skill_files(name, tenant_id=tenant_id)
                data.update({"name": name, "allowed-tools": allowed_tools})
            else:
                data.update(
                    {"name": name, "source": source, "allowed-tools": allowed_tools}
                )
                if user_id:
                    data.update({"created_by": user_id, "updated_by": user_id})
                if source_repository_id is not None:
                    data["source_repository_id"] = source_repository_id
                    result = None
                else:
                    result = skill_db.create_skill(data, tenant_id, grant_items=grant_items or [])

            try:
                self.skill_manager.save_skill(data, tenant_id=tenant_id)
                if is_zip:
                    overrides = {}
                    if rewrite_name and str(parsed.get("name") or "") != name:
                        overrides[manifest_path] = _replace_skill_frontmatter_name(text, name).encode("utf-8")
                    if config_member and existing_official_config:
                        overrides[config_member] = yaml.safe_dump(data["config_values"], allow_unicode=True).encode("utf-8")
                    if rewrite_name or overrides:
                        self._upload_zip_files(
                            content,
                            name,
                            original_root,
                            tenant_id=tenant_id,
                            file_overrides=overrides or None,
                        )
                    else:
                        self._upload_zip_files(
                            content, name, original_root, tenant_id=tenant_id
                        )
            except Exception:
                if source_repository_id is not None:
                    self._delete_local_skill_files(name, tenant_id=tenant_id)
                raise
            if source_repository_id is not None:
                from sqlalchemy import select
                from infrastructure.rdb.skill_execution_records import SkillRepository
                from management.db.skill.catalog import increment_skill_repository_downloads

                try:
                    with repository_unit_of_work() as session:
                        listing = session.scalar(select(SkillRepository).where(
                            SkillRepository.skill_repository_id == source_repository_id,
                            SkillRepository.publisher_tenant_id == tenant_id,
                            SkillRepository.status == "shared", SkillRepository.delete_flag != "Y",
                        ).with_for_update())
                        if listing is None:
                            raise SkillException("Repository listing is no longer available")
                        result = skill_db.create_skill(data, tenant_id, grant_items=grant_items or [])
                        if increment_skill_repository_downloads(repository_id=source_repository_id, user_id=user_id) != 1:
                            raise SkillException("Could not record repository installation")
                except Exception:
                    self._delete_local_skill_files(name, tenant_id=tenant_id)
                    raise
            return self._enrich_configs_from_yaml(result)

        if not user_id or not tenant_id:
            return persist()
        from management.services.skill.versions import save_catalog

        existing = skill_db.get_skill_by_name(name, tenant_id) if update else None
        return save_catalog(self, tenant_id, user_id, persist, existing=existing)

    def _save_official_archive(
        self, content, root, data, tenant_id, user_id, update,
    ):
        name = data["name"]
        tenant_dir = Path(self._local_skills_dir(tenant_id))
        destination = Path(_resolve_local_skill_path(str(tenant_dir), name))
        tenant_dir = destination.parent
        tenant_dir.mkdir(parents=True, exist_ok=True)

        with TemporaryDirectory(prefix=".official-skill-", dir=tenant_dir.parent) as temporary:
            staging = Path(temporary)
            self._upload_zip_files(content, name, root, tenant_id=tenant_id, local_skills_dir=str(staging))
            installed = staging / name
            read_skill_directory(installed)  # Validate the same tree and size limits as the runtime.
            backup = staging / ".previous"
            moved = False
            try:
                with get_db_session() as session:
                    if update:
                        result = skill_db.update_skill(name, data, tenant_id, updated_by=user_id,
                                                       from_bundle=True, db_session=session)
                        if destination.exists():
                            destination.rename(backup)
                    else:
                        result = skill_db.create_skill(data, tenant_id, from_bundle=True, db_session=session)
                    installed.rename(destination)
                    moved = True
            except BaseException:
                if moved:
                    shutil.rmtree(destination)
                if backup.exists():
                    backup.rename(destination)
                raise

        return self._enrich_configs_from_yaml(result)

    def update_skill_from_file(
        self,
        skill_name: str,
        file_content: Union[bytes, str, io.BytesIO],
        file_type: str = "auto",
        tenant_id: Optional[str] = None,
        user_id: Optional[str] = None,
        rewrite_name: bool = False,
        *,
        bundle_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Validate access before sharing the MD/ZIP replacement pipeline."""
        tenant_id = self._require_tenant_id(tenant_id)
        existing = skill_db.get_skill_by_name(skill_name, tenant_id)
        if not existing:
            raise SkillException(f"Skill not found: {skill_name}")
        if user_id is not None:
            _require_editable_skill(existing, skill_name, user_id, tenant_id)
        content, kind = normalize_skill_upload(file_content, file_type)
        saved_config = None
        if (kind == "zip" and existing.get("source") == "official"
                and knowledge_skill_tool_name(skill_name)):
            saved_config = existing.get("config_values") or {}
        return self._save_skill_upload(
            content,
            skill_name,
            kind,
            tenant_id=tenant_id,
            user_id=user_id,
            update=True,
            rewrite_name=rewrite_name,
            existing_official_config=saved_config,
            bundle_name=bundle_name,
        )

    def update_skill(
        self,
        skill_name: str,
        skill_data: Dict[str, Any],
        tenant_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Update by name, preserving the trusted internal-call permission rule."""
        return self._update_skill_record(skill_name, skill_data, tenant_id, user_id)

    def update_skill_by_id(
        self,
        skill_id: int,
        skill_data: Dict[str, Any],
        tenant_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Update by ID with mandatory edit permission and rename handling."""
        return self._update_skill_record(
            skill_id, skill_data, tenant_id, user_id, by_id=True
        )

    def _update_skill_record(
        self, identifier, skill_data, tenant_id, user_id, *, by_id=False
    ):
        tenant_id = self._require_tenant_id(tenant_id)
        try:
            lookup = skill_db.get_skill_by_id if by_id else skill_db.get_skill_by_name
            existing = lookup(identifier, tenant_id)
            if not existing:
                raise SkillException(f"Skill not found: {identifier}")
            if by_id or user_id is not None:
                _require_editable_skill(existing, identifier, user_id, tenant_id)
            # ``None`` keeps the stored grants. The grant fields never reach the
            # skill row as they come in; the row keeps a summary of the grants.
            grant_items = _resolve_skill_access_update(existing, skill_data, user_id, tenant_id)
            if "name" in skill_data and skill_data["name"] != existing["name"]:
                skill_db.require_unpinned_skill(existing["skill_id"], tenant_id)

            local_dir = self._resolve_local_skills_dir_for_overlay() if by_id else None
            if by_id and local_dir and "name" in skill_data:
                _resolve_local_skill_path(local_dir, str(skill_data["name"] or ""))
            def save():
                nonlocal local_dir
                row_data = {key: value for key, value in skill_data.items() if key not in _GRANT_FIELDS}
                persist = skill_db.update_skill_by_id if by_id else skill_db.update_skill
                result = persist(
                    identifier, row_data, tenant_id, updated_by=user_id or None, grant_items=grant_items
                )
                if not by_id:
                    local_dir = self._local_skills_dir(tenant_id)
                if not local_dir:
                    return self._enrich_configs_from_yaml(result)

                local_name = identifier
                if by_id:
                    id_name = f"skill_{int(existing['skill_id'])}"
                    id_path = _resolve_local_skill_path(local_dir, id_name)
                    local_name = (
                        id_name
                        if os.path.isdir(id_path)
                        else str(result.get("name") or existing.get("name") or "")
                    )
                    if not local_name:
                        return self._enrich_configs_from_yaml(result)

                if not row_data:
                    return self._enrich_configs_from_yaml(result)
                self._sync_updated_skill_files(
                    local_name,
                    local_dir,
                    row_data,
                    existing,
                    tenant_id,
                    previous_name=str(existing.get("name") or "") if by_id else identifier,
                    rename=by_id and local_name != f"skill_{identifier}",
                )
                return self._enrich_configs_from_yaml(result)

            if not user_id or not {"name", "description", "content", "files", "deleted_files",
                                   "config_schemas", "tool_ids"}.intersection(skill_data):
                return save()
            from management.services.skill.versions import save_catalog

            skill_data = dict(skill_data)
            return save_catalog(self, tenant_id, user_id, save, existing=existing, patch=skill_data)
        except (ForbiddenError, SkillException, ValidationError):
            raise
        except Exception as exc:
            logger.exception("Error updating skill %s", identifier)
            raise SkillException(f"Failed to update skill: {exc}") from exc

    def _sync_updated_skill_files(
        self,
        local_name,
        local_dir,
        data,
        existing,
        tenant_id,
        *,
        previous_name,
        rename,
    ):
        """Write the package before its immutable snapshot is captured."""
        if "config_values" in data:
            try:
                if data["config_values"] is None:
                    _remove_local_skill_config_yaml(local_name, local_dir)
                else:
                    _write_skill_params_to_local_config_yaml(
                        local_name,
                        _params_dict_to_storable(data["config_values"]),
                        local_dir,
                    )
            except Exception as exc:
                logger.warning(
                    "Local config/config.yaml sync failed for %s: %s", local_name, exc
                )
        try:
            local_skill = {
                "name": local_name,
                "description": data.get("description", existing.get("description", "")),
                "content": data.get("content", existing.get("content", "")),
                "tags": data.get("tags", existing.get("tags", [])),
                "allowed-tools": skill_db.get_tool_names_by_skill_name(
                    previous_name, tenant_id
                ),
                "files": data.get("files", []),
            }
            self.skill_manager.save_skill(local_skill, tenant_id=tenant_id)
            self._delete_explicitly_removed_skill_files(
                local_name,
                local_dir,
                data.get("deleted_files") or [],
            )
            old_name = previous_name.strip()
            if rename and old_name and old_name != local_name:
                self.skill_manager.delete_skill(old_name, tenant_id=tenant_id)
        except Exception as exc:
            raise SkillException("Failed to write skill files") from exc

    def delete_skill(
        self,
        skill_name: str,
        tenant_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> bool:
        """Delete a tenant skill as its creator or a tenant-wide skill manager.

        Args:
            skill_name: Name of the skill to delete
            tenant_id: Tenant ID for skill isolation. Uses instance tenant_id if not provided.
            user_id: User ID of the user performing the delete

        Returns:
            True if deleted successfully
        """
        effective_tenant_id = tenant_id or self.tenant_id
        if not effective_tenant_id:
            raise SkillException("tenant_id is required")
        try:
            skill = skill_db.get_skill_by_name(skill_name, effective_tenant_id)
            if not skill:
                return False
            if not _can_manage_skill_access(skill, user_id):
                raise ForbiddenError("Not authorized to delete this skill")

            skill_db.require_unpinned_skill(skill["skill_id"], effective_tenant_id)
            # Delete local skill files from filesystem
            skill_dir = _resolve_local_skill_path(
                self._local_skills_dir(effective_tenant_id),
                skill_name,
            )
            if os.path.exists(skill_dir):
                import shutil

                shutil.rmtree(skill_dir)
                logger.info(f"Deleted skill directory: {skill_dir}")

            # Delete from database (soft delete with updated_by)
            deleted = skill_db.delete_skill(
                skill_name, effective_tenant_id, updated_by=user_id
            )
            if deleted:
                from management.services.tag.library import TagManagementService

                TagManagementService.cleanup_resource_assignments(
                    effective_tenant_id, "skill", str(skill["skill_id"]), user_id or ""
                )
            return deleted
        except ForbiddenError:
            raise
        except Exception as e:
            logger.error(f"Error deleting skill {skill_name}: {e}")
            raise SkillException(f"Failed to delete skill: {str(e)}") from e

    def get_enabled_skills_for_agent(
        self, agent_id: int, tenant_id: str, version_no: int = 0
    ) -> List[Dict[str, Any]]:
        """Get enabled skills for a specific agent from SkillInstance table.

        Args:
            agent_id: Agent ID
            tenant_id: Tenant ID
            version_no: Version number for fetching skill instances

        Returns:
            List of enabled skill dicts
        """
        try:
            enabled_skills = skill_db.search_skills_for_agent(
                agent_id=agent_id, tenant_id=tenant_id, version_no=version_no
            )

            result = []
            for skill_instance in enabled_skills:
                skill_id = skill_instance.get("skill_id")
                skill = skill_db.get_skill_by_id(skill_id, tenant_id)
                if skill:
                    if skill_instance.get("skill_version_id"):
                        from infrastructure.rdb.resource_versions import pinned_files
                        from nexent.skills.skill_loader import SkillLoader

                        guide = SkillLoader.parse(pinned_files(tenant_id, skill_instance)["SKILL.md"].decode("utf-8-sig"))
                        skill = dict(skill, description=guide["description"], content=guide["content"])
                    effective_config_values = {}
                    if not skill_instance.get("uses_shared_tool_config"):
                        schemas = skill.get("config_schemas") or []
                        field_names = {field["name"] for field in schemas if isinstance(field, dict) and "name" in field}
                        name = skill.get("name") if skill.get("source") == "official" else None
                        effective_config_values = {
                            **skill_knowledge_params(name, skill.get("config_values") or {}, field_names),
                            **skill_knowledge_params(name, skill_instance.get("config_values") or {}, field_names),
                        }
                    # Get skill info from ag_skill_info_t (repository returns keys: name, description, content)
                    merged = {
                        "skill_id": skill_id,
                        "name": skill.get("name"),
                        "description": skill.get("description", ""),
                        "content": skill.get("content", ""),
                        "enabled": skill_instance.get("enabled", True),
                        "tool_ids": skill.get("tool_ids", []),
                        "config_schemas": skill.get("config_schemas") or [],
                        "config_values": effective_config_values,
                        **({"uses_shared_tool_config": True} if skill_instance.get("uses_shared_tool_config") else {}),
                    }
                    result.append(merged)

            return result
        except Exception as e:
            logger.error(f"Error getting enabled skills for agent: {e}")
            raise SkillException(f"Failed to get enabled skills: {str(e)}") from e

    def load_skill_directory(self, skill_name: str) -> Optional[Dict[str, Any]]:
        """Load entire skill directory including scripts.

        Args:
            skill_name: Name of the skill

        Returns:
            Dict with skill metadata and local directory path, or None if not found
        """
        try:
            return self.skill_manager.load_skill_directory(
                skill_name, tenant_id=self.tenant_id
            )
        except Exception as e:
            logger.error(f"Error loading skill directory {skill_name}: {e}")
            raise SkillException(f"Failed to load skill directory: {str(e)}") from e

    def get_skill_scripts(self, skill_name: str) -> List[str]:
        """Get list of executable scripts in skill.

        Args:
            skill_name: Name of the skill

        Returns:
            List of script file paths
        """
        try:
            return self.skill_manager.get_skill_scripts(
                skill_name, tenant_id=self.tenant_id
            )
        except Exception as e:
            logger.error(f"Error getting skill scripts {skill_name}: {e}")
            raise SkillException(f"Failed to get skill scripts: {str(e)}") from e

    def build_skills_summary(
        self,
        available_skills: Optional[List[str]] = None,
        agent_id: Optional[int] = None,
        tenant_id: Optional[str] = None,
        version_no: int = 0,
    ) -> str:
        """Build skills summary with whitelist filter for prompt injection.

        Args:
            available_skills: Optional whitelist of skill names to include.
                             If provided, only skills in this list will be included.
            agent_id: Agent ID for fetching skill instances
            tenant_id: Tenant ID for fetching skill instances
            version_no: Version number for fetching skill instances

        Returns:
            XML-formatted skills summary
        """
        try:
            skills_to_include = []

            if agent_id and tenant_id:
                # Get skills from SkillInstance table
                agent_skills = skill_db.search_skills_for_agent(
                    agent_id=agent_id, tenant_id=tenant_id, version_no=version_no
                )

                for skill_instance in agent_skills:
                    skill_id = skill_instance.get("skill_id")
                    skill = skill_db.get_skill_by_id(skill_id, tenant_id)
                    if skill:
                        if (
                            available_skills is not None
                            and skill.get("name") not in available_skills
                        ):
                            continue
                        # Get skill info from ag_skill_info_t (repository returns keys: name, description)
                        skills_to_include.append(
                            {
                                "name": skill.get("name"),
                                "description": skill.get("description", ""),
                            }
                        )
            else:
                # Fallback: use all skills from the current tenant
                effective_tenant_id = tenant_id or self.tenant_id
                if effective_tenant_id:
                    all_skills = skill_db.list_skills(effective_tenant_id)
                else:
                    all_skills = []
                skills_to_include = all_skills
                if available_skills is not None:
                    available_set = set(available_skills)
                    skills_to_include = [
                        s for s in all_skills if s.get("name") in available_set
                    ]

            if not skills_to_include:
                return ""

            def escape_xml(s: str) -> str:
                if s is None:
                    return ""
                return (
                    str(s)
                    .replace("&", "&amp;")
                    .replace("<", "&lt;")
                    .replace(">", "&gt;")
                )

            lines = ["<skills>"]
            for skill in skills_to_include:
                name = escape_xml(skill.get("name", ""))
                description = escape_xml(skill.get("description", ""))

                lines.append("  <skill>")
                lines.append(f"    <name>{name}</name>")
                lines.append(f"    <description>{description}</description>")
                lines.append("  </skill>")

            lines.append("</skills>")

            return "\n".join(lines)
        except Exception as e:
            logger.error(f"Error building skills summary: {e}")
            raise SkillException(f"Failed to build skills summary: {str(e)}") from e

    def get_skill_content(
        self, skill_name: str, tenant_id: Optional[str] = None
    ) -> str:
        """Get skill content for runtime loading.

        Args:
            skill_name: Name of the skill to load
            tenant_id: Tenant ID for filtering. Uses instance tenant_id if not provided.

        Returns:
            Skill content in markdown format
        """
        effective_tenant_id = tenant_id or self.tenant_id
        if not effective_tenant_id:
            return ""
        try:
            skill = skill_db.get_skill_by_name(skill_name, effective_tenant_id)
            return skill.get("content", "") if skill else ""
        except Exception as e:
            logger.error(f"Error getting skill content {skill_name}: {e}")
            raise SkillException(f"Failed to get skill content: {str(e)}") from e

    def get_skill_file_tree(
        self, skill_name: str, tenant_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Get file tree structure of a skill.

        Args:
            skill_name: Name of the skill
            tenant_id: Tenant ID (reserved for future multi-tenant support)

        Returns:
            Dict with file tree structure, or None if not found
        """
        try:
            effective_tenant_id = tenant_id or self.tenant_id
            tree = self.skill_manager.get_skill_file_tree(
                skill_name, tenant_id=effective_tenant_id
            )
            if not tree:
                return tree

            to_probe: list[tuple[Dict[str, Any], str]] = []

            def collect_files(node: Dict[str, Any], parent_path: str = "") -> None:
                is_root = (
                    not parent_path
                    and node.get("type") == "directory"
                    and node.get("name") == skill_name
                )
                relative_path = (
                    parent_path
                    if is_root
                    else (
                        f"{parent_path}/{node.get('name')}"
                        if parent_path
                        else str(node.get("name") or "")
                    )
                )
                if node.get("type") == "file":
                    status = _preview_status_from_path(relative_path)
                    if status is None:
                        to_probe.append((node, relative_path))
                    else:
                        node["preview_status"] = status
                for child in node.get("children") or []:
                    collect_files(child, relative_path)

            collect_files(tree)
            if to_probe:
                statuses = _probe_skill_file_preview_statuses(
                    self._local_skills_dir(effective_tenant_id),
                    skill_name,
                    [path for _, path in to_probe],
                )
                for (node, _), status in zip(to_probe, statuses):
                    node["preview_status"] = status
            return tree
        except Exception as e:
            logger.error(f"Error getting skill file tree: {e}")
            raise SkillException(f"Failed to get skill file tree: {str(e)}") from e

    def get_skill_file_content(
        self, skill_name: str, file_path: str, tenant_id: Optional[str] = None
    ) -> Optional[DecodedSkillFile]:
        """Get content of a specific file within a skill.

        Args:
            skill_name: Name of the skill
            file_path: Relative path to the file within the skill directory
            tenant_id: Tenant ID (reserved for future multi-tenant support)

        Returns:
            File content as string, or None if file not found
        """
        try:
            effective_tenant_id = tenant_id or self.tenant_id
            local_skills_dir = self._local_skills_dir(effective_tenant_id)
            full_path = _resolve_local_skill_path(
                local_skills_dir,
                skill_name,
                file_path,
            )
            local_root = os.path.realpath(local_skills_dir)
            skill_root = os.path.realpath(
                _resolve_local_skill_path(local_skills_dir, skill_name)
            )
            full_path = os.path.realpath(full_path)
            if not full_path.startswith(
                local_root + os.sep
            ) or not full_path.startswith(skill_root + os.sep):
                raise ForbiddenError("Unsafe local skill path")

            try:
                if (
                    _skill_file_preview_status(local_skills_dir, skill_name, file_path)
                    == "unsupported"
                ):
                    raise UnsupportedSkillFilePreview(
                        f"Unsupported skill file preview: {file_path}"
                    )
                with open(full_path, "rb") as f:
                    raw = f.read()
                if isinstance(raw, str):
                    return DecodedSkillFile(raw, "utf-8")
                if _is_obviously_binary(raw):
                    raise UnsupportedSkillFilePreview(
                        f"Unsupported skill file preview: {file_path}"
                    )
                return decode_skill_text(raw)
            except FileNotFoundError:
                logger.warning("Skill file not found: %s/%s", skill_name, file_path)
                return None
            except UnsupportedSkillFilePreview:
                raise
        except ForbiddenError:
            logger.warning("Rejected unsafe file read for skill '%s'", skill_name)
            raise
        except UnsupportedSkillFilePreview:
            raise
        except Exception as e:
            logger.error(f"Error reading skill file {skill_name}/{file_path}: {e}")
            raise SkillException(f"Failed to read skill file: {str(e)}") from e

    # ============== Skill Instance Methods ==============

    def create_or_update_skill_instance(
        self, skill_info, tenant_id: str, user_id: str, version_no: int = 0
    ):
        """Create or update a skill instance for an agent.

        Args:
            skill_info: Skill instance information (SkillInstanceInfoRequest or dict)
            tenant_id: Tenant ID
            user_id: User ID (will be set as created_by/updated_by)
            version_no: Version number (default 0 for draft)

        Returns:
            Created or updated skill instance dict
        """
        from management.services.skill.shared_tool import save_skill_binding

        return save_skill_binding(skill_info, tenant_id, user_id, version_no=version_no)

    def list_skill_instances(
        self, agent_id: int, tenant_id: str, version_no: int = 0
    ) -> List[Dict[str, Any]]:
        """List all skill instances for an agent.

        Args:
            agent_id: Agent ID
            tenant_id: Tenant ID
            version_no: Version number (default 0 for draft)

        Returns:
            List of skill instance dicts
        """
        from management.db.skill import repository as skill_db_module

        return skill_db_module.query_skill_instances_by_agent_id(
            agent_id=agent_id, tenant_id=tenant_id, version_no=version_no
        )

    def get_skill_instance(
        self, agent_id: int, skill_id: int, tenant_id: str, version_no: int = 0
    ) -> Optional[Dict[str, Any]]:
        """Get a specific skill instance for an agent.

        Args:
            agent_id: Agent ID
            skill_id: Skill ID
            tenant_id: Tenant ID
            version_no: Version number (default 0 for draft)

        Returns:
            Skill instance dict or None if not found
        """
        from management.db.skill import repository as skill_db_module

        return skill_db_module.query_skill_instance_by_id(
            agent_id=agent_id,
            skill_id=skill_id,
            tenant_id=tenant_id,
            version_no=version_no,
        )

    def create_skill_from_zip_bytes(
        self,
        zip_bytes: bytes,
        skill_name: Optional[str] = None,
        source: str = "import",
        user_id: Optional[str] = None,
        tenant_id: Optional[str] = None,
        skip_duplicate_check: bool = False,
        grant_items: list | GrantScope | None = None,
        source_repository_id: Optional[int] = None,
        *,
        bundle_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Import through the shared pipeline with optional frontmatter rename.

        A skill imported this way gets no grant unless ``grant_items`` states
        one, so it is visible to its creator and to full-scope roles only.
        """
        return self._save_skill_upload(
            zip_bytes,
            skill_name,
            "zip",
            tenant_id=tenant_id,
            user_id=user_id,
            source=source,
            source_repository_id=source_repository_id,
            skip_duplicate_check=skip_duplicate_check,
            grant_items=grant_items,
            rewrite_name=True,
            bundle_name=bundle_name,
        )

    def export_visible_skill(self, skill_id: int, user_id: str, tenant_id: str) -> bytes:
        """Export the saved file package for a skill visible to the caller."""
        import base64

        skill = skill_db.get_skill_by_id(skill_id, tenant_id)
        if not skill:
            raise FileNotFoundError("Skill not found")
        if skill_access(skill, user_id, tenant_id) is None:
            raise ForbiddenError("You are not authorized to view this skill")

        name = skill["name"]
        archives = self.export_skills_by_names([name], tenant_id=tenant_id)
        if not archives:
            raise FileNotFoundError("Skill archive not found")
        archive = base64.b64decode(archives[0]["skill_zip_base64"], validate=True)
        with zipfile.ZipFile(io.BytesIO(archive)) as files:
            guide_path = f"{name}/skill.md".casefold()
            if not any(path.casefold() == guide_path for path in files.namelist()):
                raise FileNotFoundError("Skill archive has no SKILL.md")
        return archive


# ============== Skill List Initialization ==============
