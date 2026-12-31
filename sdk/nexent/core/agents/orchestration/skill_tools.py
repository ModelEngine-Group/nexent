# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Build the fixed file and skill tools from already authorized skill records."""

import json

from nexent.core.agents.contracts.config import ToolConfig
from nexent.core.agents.prompt import get_builtin_tool_descriptions


def build_fixed_skill_tools(
    agent_id: int, tenant_id: str, version_no: int, enabled_skills: list[dict], file_context: dict | None = None,
    *, skills_path: str | None,
    s3_descriptions: dict[str, tuple[str | None, str | None]] | None = None,
) -> list[ToolConfig]:
    """Use the same built-ins for executable configurations and capability inspection."""

    skill_context = {
        "agent_id": agent_id,
        "tenant_id": tenant_id,
        "version_no": version_no,
    }
    file_context = dict(file_context or {})
    tool_prose_en = get_builtin_tool_descriptions("en")
    tool_prose_zh = get_builtin_tool_descriptions("zh")
    s3_descriptions = s3_descriptions or {}
    download_en, download_zh = s3_descriptions.get("download_from_s3", (None, None))
    upload_en, upload_zh = s3_descriptions.get("upload_to_s3", (None, None))
    skill_snapshot_root = next(
        (
            str(skill.get("_snapshot_root"))
            for skill in enabled_skills
            if skill.get("_snapshot_root")
        ),
        None,
    )

    skill_config_values = {
        skill.get("name", ""): dict(skill.get("config_values") or {})
        for skill in enabled_skills
        if skill.get("name")
    }
    skill_name_to_id = {
        skill.get("name"): skill.get("skill_id")
        for skill in enabled_skills
        if skill.get("name") and skill.get("skill_id") is not None
    }

    shared_config_names = sorted({
        skill["name"] for skill in enabled_skills
        if skill.get("name") and (skill.get("uses_shared_tool_config") or skill.get("shared_tool"))
    })
    tools: list[ToolConfig] = []
    if skill_config_values:
        tools.extend(
            [
                ToolConfig(
                    class_name="RunSkillScriptTool",
                    name="run_skill_script",
                    description=tool_prose_en["run_skill_script"],
                    description_zh=tool_prose_zh["run_skill_script"],
                    inputs=(
                        '{"skill_name": "str", "script_path": "str", '
                        '"params": "str", "source": "str"}'
                    ),
                    output_type="string",
                    params={
                        "local_skills_dir": skill_snapshot_root
                        or skills_path,
                        "isolated_skills_root": bool(skill_snapshot_root),
                        "workspace_path": file_context.get("workspace_path"),
                        "authorized_skill_names": sorted(skill_config_values),
                        "skill_name_to_id": skill_name_to_id,
                    },
                    source="builtin",
                    usage="builtin",
                    metadata=skill_context,
                ),
                ToolConfig(
                    class_name="ReadSkillMdTool",
                    name="read_skill_md",
                    description=tool_prose_en["read_skill_md"],
                    description_zh=tool_prose_zh["read_skill_md"],
                    inputs='{"skill_name": "str", "additional_files": "list[str]"}',
                    output_type="string",
                    params={
                        "local_skills_dir": skill_snapshot_root
                        or skills_path,
                        "isolated_skills_root": bool(skill_snapshot_root),
                        "authorized_skill_names": sorted(skill_config_values),
                        "skill_name_to_id": skill_name_to_id,
                        **({"shared_config_skill_names": shared_config_names} if shared_config_names else {}),
                    },
                    source="builtin",
                    usage="builtin",
                    metadata=skill_context,
                ),
                ToolConfig(
                    class_name="ReadSkillConfigTool",
                    name="read_skill_config",
                    description=tool_prose_en["read_skill_config"],
                    description_zh=tool_prose_zh["read_skill_config"],
                    inputs='{"skill_name": "str"}',
                    output_type="string",
                    params={
                        "local_skills_dir": skill_snapshot_root
                        or skills_path,
                        "config_overrides": skill_config_values,
                        "authorized_skill_names": sorted(skill_config_values),
                    },
                    source="builtin",
                    usage="builtin",
                    metadata=skill_context,
                ),
            ]
        )

    tools.extend(
        [
            ToolConfig(
                class_name="DownloadFromS3Tool",
                name="download_from_s3",
                description=download_en,
                description_zh=download_zh,
                inputs=json.dumps(
                    {
                        "s3_path": {
                            "type": "string",
                            "description": tool_prose_en["s3_path"],
                            "description_zh": tool_prose_zh["s3_path"],
                        },
                        "local_filename": {
                            "type": "string",
                            "description": tool_prose_en["local_filename"],
                            "description_zh": tool_prose_zh["local_filename"],
                            "nullable": True,
                        },
                    }
                ),
                output_type="string",
                params={
                    "workspace_path": file_context.get(
                        "workspace_path", "/mnt/nexent/workdir"
                    )
                },
                source="builtin",
                usage="builtin",
                metadata=file_context,
            ),
            ToolConfig(
                class_name="UploadToS3Tool",
                name="upload_to_s3",
                description=upload_en,
                description_zh=upload_zh,
                inputs=json.dumps(
                    {
                        "file_path": {
                            "type": "string",
                            "description": tool_prose_en["file_path"],
                            "description_zh": tool_prose_zh["file_path"],
                        },
                        "target_filename": {
                            "type": "string",
                            "description": tool_prose_en["target_filename"],
                            "description_zh": tool_prose_zh["target_filename"],
                            "nullable": True,
                        },
                    }
                ),
                output_type="string",
                params={
                    "workspace_path": file_context.get(
                        "workspace_path", "/mnt/nexent/workdir"
                    )
                },
                source="builtin",
                usage="builtin",
                metadata=file_context,
            ),
        ]
    )
    return tools
