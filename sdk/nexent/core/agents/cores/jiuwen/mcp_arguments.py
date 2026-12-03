# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Preserve MCP argument presence after native schema formatting."""

from copy import deepcopy

from jsonschema.validators import validator_for
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012


_MISSING = object()


class MCPArgumentPresence:
    def __init__(self, schema):
        self.schema = schema or {}
        self.validator = validator_for(self.schema)(self.schema)
        self.resolver = Registry().resolver_with_root(self._resource(self.schema))

    @staticmethod
    def _resource(schema):
        return Resource.from_contents(schema, default_specification=DRAFT202012)

    def _matches(self, instance, schema, resolver):
        return not any(self.validator.descend(instance, schema, resolver=resolver))

    def _applicable(self, schema, instance, resolver, seen=frozenset()):
        """Follow references and applicable branches without borrowing sibling defaults."""
        if not isinstance(schema, dict) or id(schema) in seen:
            return
        seen = seen | {id(schema)}
        yield schema, resolver
        if "$ref" in schema:
            resolved = resolver.lookup(schema["$ref"])
            yield from self._applicable(resolved.contents, instance, resolved.resolver, seen)
        for keyword in ("allOf", "anyOf", "oneOf"):
            for branch in schema.get(keyword, []):
                if keyword == "allOf" or self._matches(instance, branch, resolver):
                    scoped = resolver.in_subresource(self._resource(branch))
                    yield from self._applicable(branch, instance, scoped, seen)
        if "if" in schema:
            branch = schema.get("then" if self._matches(instance, schema["if"], resolver) else "else")
            if branch is not None:
                yield from self._applicable(branch, instance, resolver.in_subresource(self._resource(branch)), seen)

    def _expand(self, contexts, instance):
        return [part for schema, resolver in contexts for part in self._applicable(schema, instance, resolver)]

    def restore(self, formatted, supplied):
        return self._restore(formatted, supplied, self._expand([(self.schema, self.resolver)], supplied))

    def _restore(self, value, supplied, contexts):
        if isinstance(value, dict):
            original = supplied if isinstance(supplied, dict) else {}
            result = {}
            for name, item in value.items():
                children = []
                for schema, resolver in contexts:
                    child = schema.get("properties", {}).get(name, schema.get("additionalProperties", {}))
                    children.append((child, resolver.in_subresource(self._resource(child))))
                source = original.get(name, _MISSING)
                active = self._expand(children, item if source is _MISSING else source)
                if source is _MISSING:
                    default = next((schema["default"] for schema, _ in active if "default" in schema), _MISSING)
                    if item is None and default is _MISSING:
                        continue
                    if default is not _MISSING:
                        source = default
                        if item is None:
                            item = deepcopy(default)
                result[name] = self._restore(item, source, active)
            return result
        if isinstance(value, list):
            original = supplied if isinstance(supplied, list) else []
            result = []
            for index, item in enumerate(value):
                children = []
                for schema, resolver in contexts:
                    prefix = schema.get("prefixItems", [])
                    child = prefix[index] if index < len(prefix) else schema.get("items", {})
                    children.append((child, resolver.in_subresource(self._resource(child))))
                source = original[index] if index < len(original) else item
                result.append(self._restore(item, source, self._expand(children, source)))
            return result
        return value
