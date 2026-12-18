# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve signed evaluation changes after the normal AgentOS resource checks."""

import hashlib
import json
from functools import lru_cache, wraps
from inspect import signature
from pathlib import Path

import yaml

from contracts.constants import environment
from contracts.evolution_skill import check_script, script_digest
from infrastructure.skill_execution import derived_skill_name
from nexent.core.agents.resources.tool_schemas import parse_mcp_tool_inputs
from nexent.skills.skill_loader import SkillLoader


def digest(value):
    raw = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


@lru_cache(maxsize=1)
def _build_id():
    from nexent.core.agents import cores

    root = Path(__file__).parent
    core_root = Path(cores.__file__).parent
    checksum = hashlib.sha256()
    for directory in (root, core_root):
        for path in sorted(directory.rglob("*.py")):
            checksum.update(path.relative_to(directory).as_posix().encode())
            checksum.update(path.read_bytes())
    return f"{environment.APP_VERSION}:{checksum.hexdigest()[:20]}"


def runtime_profile():
    return {"core": environment.NEXENT_AGENT_CORE, "runtime_build": _build_id()}


async def verify_replay(payload, actor):
    """Discover live MCP annotations for the frozen root and child bindings."""
    import asyncio
    from nexent.core.agents.resources.mcp import supports_read_only_replay
    from nexent.core.concurrency import run_blocking
    from runtime.agentos.prepared_mcp import PreparedMCP

    tools = PreparedMCP(actor)
    resources = [payload.resource]
    while resources:
        current = resources.pop()
        resources.extend(current.subagents)
        if any(binding.tool_id == "mcp" for binding in current.tools):
            await run_blocking("evaluation-mcp", tools.materialize, current, owner="runtime", lane="control-io")
    for host in tools.hosts.values():
        async with asyncio.timeout(environment.MCP_REQUEST_TIMEOUT_SECONDS):
            if not await supports_read_only_replay(host):
                return False
    return True


def overlay_tool(tool, row, changes):
    """Resolve a single detached ToolConfig without rewriting the persisted catalog."""
    description = row.get("description_override")
    descriptions = dict(row.get("parameter_description_overrides") or {})
    params = dict(tool.params or {})
    for change in changes:
        if not change["component"].startswith("tool_") or change["binding_id"] != row["tool_instance_id"]:
            continue
        if row["tool_id"] != change["tool_id"]:
            raise ValueError("tool_binding_changed")
        path, value = change["field_path"], change["after"]
        if change["component"] == "tool_description" and path == "description":
            description = value
        elif change["component"] == "tool_parameter_description":
            prefix, key, suffix = path.split(".")
            if prefix != "inputs" or suffix != "description":
                raise ValueError("invalid_parameter_path")
            descriptions[key] = value
        elif change["component"] == "tool_config" and path.startswith("params."):
            key = path.removeprefix("params.")
            valid = (key == "top_k" and type(value) is int and 1 <= value <= 10
                     or key == "threshold" and type(value) is float and 0 <= value <= 1)
            if not valid or key not in params or type(params[key]) is not type(value):
                raise ValueError("invalid_tool_preset")
            params[key] = value
        else:
            raise ValueError("unknown_tool_change")
    updates = {}
    if description:
        updates.update(description=description, description_zh=description)
    if descriptions:
        schema = parse_mcp_tool_inputs(tool)
        properties = schema.get("properties", schema)
        for key, value in descriptions.items():
            if key not in properties or not isinstance(properties[key], dict):
                raise ValueError("unknown_tool_input")
            properties[key]["description"] = value
            if "description_zh" in properties[key]:
                properties[key]["description_zh"] = value
        updates["inputs"] = json.dumps(schema, ensure_ascii=False)
    if params != (tool.params or {}):
        updates["params"] = params
    if not updates:
        return tool
    bound = tool.model_copy(update=updates)
    bound._binding_override = True
    return bound


def overlay_skill(row, files, changes, *, candidate_id=None):
    """Copy only the authorized guide; all scripts and other metadata survive."""
    edits = [d for d in changes if d["component"].startswith("skill_") and d["binding_id"] == row["instance_id"]]
    if not edits:
        return files
    text = files["SKILL.md"].decode("utf-8-sig")
    parsed = SkillLoader.parse(text)
    frontmatter, body = SkillLoader._split_frontmatter(text)
    meta = yaml.safe_load(SkillLoader._fix_yaml_frontmatter(frontmatter))
    if parsed["name"] != row["name"]:
        raise ValueError("skill_name_changed")
    files = files.copy()
    for change in edits:
        if change["skill_id"] != row["skill_id"]:
            raise ValueError("skill_binding_changed")
        if change["component"] == "skill_description" and change["field_path"] == "description":
            meta["description"] = change["after"]
        elif change["component"] == "skill_content" and change["field_path"] == "content":
            body = change["after"]
        elif change["component"] == "skill_script":
            path = change["field_path"]
            if files.get(path) != change["before"].encode():
                raise ValueError("skill_script_changed")
            check_script(path, change["after"])
            files[path] = change["after"].encode()
        else:
            raise ValueError("unknown_skill_change")
    if candidate_id is not None:
        meta["name"] = derived_skill_name(row["name"], candidate_id, row["instance_id"])
    header = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False)
    content = f"---\n{header}---\n{body}"
    checked = SkillLoader.parse(content)
    if checked["description"] != meta["description"] or checked["content"] != body.strip():
        raise ValueError("skill_render_mismatch")
    return {**files, "SKILL.md": content.encode()}


def _message_text(parts):
    if isinstance(parts, str):
        return parts
    return "\n".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))


def synchronize_catalog(items, tools):
    """Keep the localized system catalog aligned with resolved instance overrides."""
    overrides = {tool.name: tool for tool in tools if getattr(tool, "_binding_override", False) is True}
    for item in items or ():
        if item.get("type") == "tool" and (tool := overrides.get(item["content"]["name"])):
            item["content"].update(description=tool.description, description_zh=tool.description_zh, inputs=tool.inputs)


class EvaluationProbe:
    """Run-local evidence from root model requests, tool calls and skill reads."""

    def __init__(self, scope, resource):
        self.scope = scope
        self.resource = resource
        self.language = "zh"
        self.guides = {}
        self.script_files = {}
        self.names = {}
        self.tools = {}
        self.skills = {}
        self.requests = []
        self.blocked = False
        self.prompt = next((x["content"]["text"] for x in self.items if x["id"] == "system:duty"), None)
        self.prompt_digest = None

    @property
    def items(self):
        options = self.resource.evaluation_options
        return (options.context_items or []) if options else []

    def items_from_config(self, config):
        if config.agent_core != self.scope.expected_core:
            raise ValueError("core_changed")

    def bind_tool(self, tool, row):
        name = tool.name
        self.tools[name] = {
            "name": name, "binding_id": row["tool_instance_id"], "tool_id": row["tool_id"],
            "calls": [], "parameter_digests": {},
        }
        bound = overlay_tool(tool, row, self.scope.changes)
        bound._evolution_binding_id = row["tool_instance_id"]
        return bound

    def install_skill(self, tenant_id):
        """Materialize a not-yet-published guide in the run-local Skill directory."""
        from contracts.agentos import EvaluationSkillTool
        from infrastructure.agent_preparation_skill_tools import build_fixed_skill_tools
        from infrastructure.agent_snapshot import _builtin_binding
        from infrastructure.skill_execution import skill_path_segment
        from nexent.core.agents.prompt import AgentPromptBundle, AgentPromptComposer

        draft = self.scope.new_skill.model_dump(exclude_none=True)
        name = skill_path_segment(draft["name"])
        record = {"name": name, "description": draft["description"]}
        resource = self.resource
        manager = bool(resource.subagents or resource.external_a2a)
        composer = AgentPromptComposer(AgentPromptBundle.from_resource(
            role="manager" if manager else "managed", language=self.language, portable=True,
        ))
        tools = {}
        if not (resource.skill_refs or resource.workbench_skill_refs):
            for tool in build_fixed_skill_tools(resource.agent_id, tenant_id, resource.version_no, [record]):
                if tool.name in set(EvaluationSkillTool):
                    tools[tool.name] = tool
                    resource.tools.append(_builtin_binding(tool))
        inputs = composer.compose_context_inputs(
            language=self.language, is_manager=manager, skills=[record], tools=tools,
        )
        catalog = resource.evaluation_options.context_items
        known = {item["id"] for item in catalog}
        for item in inputs:
            if item.id not in known and (item.id.startswith(("skill:", "tool:"))
                                         or item.id == "system:available_resources_header"):
                catalog.append(item.model_dump(mode="json"))
        header = yaml.safe_dump(record, allow_unicode=True, sort_keys=False)
        text = f"---\n{header}---\n{draft['content']}"
        files = {path: code.encode() for path, code in draft.get("files", {}).items()}
        return self.stage_skill(dict(record, instance_id=None, skill_id=None), {"SKILL.md": text.encode(), **files})

    def stage_skill(self, row, files):
        files = overlay_skill(row, files, self.scope.changes, candidate_id=self.scope.candidate_id)
        guide = SkillLoader.parse(files["SKILL.md"].decode("utf-8-sig"))
        name = guide["name"]
        if name in self.skills:
            raise ValueError("duplicate_skill")
        for grant in self.scope.script_grants:
            if grant.candidate_id is not None:
                if row["skill_id"] is not None or grant.candidate_id != self.scope.candidate_id:
                    continue
            elif (grant.binding_id, grant.skill_id) != (row.get("instance_id"), row["skill_id"]):
                continue
            code = files[grant.path].decode("utf8")
            check_script(grant.path, code, new=grant.candidate_id is not None)
            if grant.sha256 != script_digest(code):
                raise ValueError("skill_script_changed")
            self.script_files[name, grant.path] = grant
        self.names[row["name"]] = name
        self.guides[name] = guide["content"].strip()
        self.skills[name] = {
            "binding_id": row.get("instance_id"), "skill_id": row["skill_id"], "name": name,
            "agent_id": self.resource.agent_id,
            "file_digest": digest(files["SKILL.md"].decode("utf-8-sig")), "skill_read": False,
        }
        for item in self.items:
            if item["type"] == "skill" and item["content"]["name"] == row["name"]:
                if name != row["name"]:
                    item["id"] = "skill:" + name
                    item["source"] = [item["id"]]
                item["content"].update(name=name, description=guide["description"])
        return files

    def model_request(self, messages, definitions=()):
        # Ignore user history and tool output when proving visibility of a declaration.
        parts = []
        for msg in messages:
            if isinstance(msg, dict):
                role, content = msg.get("role"), msg.get("content")
            else:
                role = getattr(msg, "semantic_role", None) or getattr(msg, "role", "")
                content = getattr(msg, "content_parts", None) or getattr(msg, "content", "")
            if role in ("system", "developer", "application_instruction"):
                parts.append(_message_text(content or ""))
        system = "\n".join(parts)
        cards = {tool.name: tool for tool in definitions}
        self.requests.append(digest([
            [m.model_dump(exclude={"message_id"}) if hasattr(m, "model_dump") else m for m in messages],
            [v.model_dump(mode="json") for v in cards.values()],
        ]))
        if self.prompt and self.prompt in system:
            business = next((c["after"] for c in self.scope.changes if c["component"] == "prompt"), self.prompt)
            if business in self.prompt:
                self.prompt_digest = digest(business)
        for item in self.items:
            content = item["content"]
            if item["type"] == "skill" and content["name"] in self.skills:
                name, description = content["name"], content["description"]
                if name in system and description and description in system:
                    self.skills[name]["description_digest"] = digest(description)
            if item["type"] != "tool" or content["name"] not in self.tools:
                continue
            name = content["name"]
            evidence = self.tools[name]
            if name in cards:
                card = cards[name]
                evidence["tool_description_digest"] = digest(card.description)
                schema = card.input_schema
            elif not cards and name in system:
                for text in (content.get("description_zh"), content.get("description")):
                    if text and text in system:
                        evidence["tool_description_digest"] = digest(text)
                        break
                raw = content.get("inputs")
                schema = json.loads(raw) if isinstance(raw, str) and raw.lstrip().startswith("{") else {}
            else:
                continue
            for key, spec in schema.get("properties", schema).items():
                text = spec.get("description") if isinstance(spec, dict) else None
                if text and (name in cards or text in system):
                    evidence["parameter_digests"][key] = digest(text)

    def _script(self, tool, forward, args, kwargs):
        """Check the actual staged file, never a caller-provided workspace path."""
        try:
            arguments = signature(forward).bind(*args, **kwargs)
            arguments.apply_defaults()
            data = arguments.arguments
            name, path = data["skill_name"], data["script_path"]
            grant = self.script_files.get((name, path))
            if (not grant or data.get("source", "skill") != "skill" or tool.execution_backend is None
                    or not tool.isolated_skills_root or tool.artifact_uploader is not None):
                raise ValueError("script_not_authorized")
            base = Path(tool.local_skills_dir) / tool.tenant_id / name
            actual = base / path
            if (actual.resolve(strict=True) != actual.absolute() or not actual.is_file()
                    or hashlib.sha256(actual.read_bytes()).hexdigest() != grant.sha256):
                raise ValueError("skill_script_changed")
        except (AttributeError, KeyError, TypeError, ValueError, OSError) as exc:
            self.blocked = True
            raise PermissionError("Script outside replay scope") from exc
        call = dict(path=path, sha256=grant.sha256, success=False, arguments_digest=digest(data.get("params")))
        self.skills[name].setdefault("script_calls", []).append(call)
        result = forward(*args, **kwargs)
        call["result_digest"] = digest(result)
        payload = tool._parse_result_payload(result) or {}
        call["success"] = bool(result) and not str(result).startswith((
            "[SkillNotFoundError]", "[SkillScriptNotFoundError]", "[FileNotFoundError]", "[TimeoutError]",
            "[UnexpectedError]",
        )) and not payload.get("error") and payload.get("success") is not False and not payload.get("exit_code")
        return result

    def observe_tool(self, tool, config):
        name = config.name
        if name not in self.tools and config.class_name not in {
            "ReadSkillMdTool", "RunSkillScriptTool", "UploadToS3Tool",
        }:
            return
        forward = tool.forward

        @wraps(forward)
        def observed(*args, **kwargs):
            if config.class_name == "RunSkillScriptTool":
                return self._script(tool, forward, args, kwargs)
            if config.class_name == "UploadToS3Tool":
                self.blocked = True
                raise PermissionError("A replay cannot execute a script or publish artifacts")
            result = forward(*args, **kwargs)
            if config.class_name == "ReadSkillMdTool":
                skill = kwargs.get("skill_name", args[0] if args else None)
                files = kwargs.get("additional_files", args[1] if len(args) > 1 else None)
                if skill in self.skills and (not files or "SKILL.md" in files):
                    guide = self.guides[skill]
                    if guide and guide in result:
                        entry = self.skills[skill]
                        entry["skill_read"] = True
                        entry["content_digest"] = digest(guide)
            else:
                settings = {key: getattr(tool, key) for key in ("top_k", "threshold")
                            if type(getattr(tool, key, None)) in (int, float)}
                arguments = signature(forward).bind_partial(*args, **kwargs).arguments
                self.record_call(config, arguments, result, settings)
            return result

        tool.forward = observed

    def record_call(self, config, arguments, result, params=None):
        entry = self.tools.get(config.name)
        if entry and getattr(config, "_evolution_binding_id", None) == entry["binding_id"]:
            entry["calls"].append({
                "params": params or {}, "arguments": arguments or {}, "output_digest": digest(result),
            })

    def receipt(self, execution_id, events):
        from runtime.agentos.evaluation import collect_root_answer

        for event in events:
            if event.get("invocation_id") is not None or event.get("type") != "tool":
                continue
            name = event.get("tool_name")
            if name in self.tools:
                self.tools[name].setdefault("arguments", []).append(event.get("tool_arguments", {}))
        evidence = {
            "requests": self.requests, "prompt_section_digest": self.prompt_digest,
            "skills": list(self.skills.values()), "tools": list(self.tools.values()), "blocked": self.blocked,
        }
        scope = self.scope
        return {
            **runtime_profile(), **evidence, "execution_id": execution_id, "task_id": scope.task_id,
            "attempt_id": scope.attempt_id, "candidate_id": scope.candidate_id,
            "phase": scope.phase, "case_id": scope.case_id,
            "asset_digest": scope.asset_digest, "effective_digest": digest(evidence),
            "root_answer": collect_root_answer(events),
        }
