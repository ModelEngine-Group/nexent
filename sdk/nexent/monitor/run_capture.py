# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Safe immutable input and lifecycle capture at the actual Agent worker boundary."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import fields, is_dataclass
from functools import wraps
from importlib.metadata import PackageNotFoundError, version

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel

from nexent.core.agents.contracts.adapter import ModelOutputProtocolExhaustedError
from nexent.core.agents.contracts.output import RunResult

from .agent_core import CORE_PACKAGES, recorded_core
from .agent_failure import worker_failure_reason
from .duration import duration_attributes
from .local_content import local_capture_enabled, local_content_value, safe_local_content, set_local_span_content
from .tool_arguments import ACTION_REASON_CODES, TOOL_ARGUMENT_REASON_CODES, valid_diagnostic_name


def _gap(span, field):
    try:
        span.set_attributes({'nexent.trajectory.gap': True, f'nexent.availability.{field}': 'serialization_failed'})
    except Exception:
        pass


def _dto(value):
    return local_content_value(value)


def _configuration(value, availability, path='effective_config'):
    if isinstance(value, BaseModel):
        value = value.model_dump(mode='python')
    elif is_dataclass(value) and not isinstance(value, type):
        value = {field.name: getattr(value, field.name) for field in fields(value)}
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if (key in {'url', 'base_url', 'api_base', 'endpoint', 'credential_ref', 'http_headers',
                        'auth_headers', 'api_key', 'connection_rules', 'connection', 'provenance'}
                    or key.endswith('_url')):
                availability[f'{path}.{key}'] = {'status': 'redacted', 'reason_code': 'connection_private'}
            else:
                result[key] = _configuration(item, availability, f'{path}.{key}')
        return result
    if isinstance(value, list):
        return [_configuration(item, availability, f'{path}.{i}') for i, item in enumerate(value)]
    try:
        return _dto(value)
    except ValueError:
        availability[path] = {'status': 'unsupported', 'reason_code': 'runtime_collaborator'}
        return None


def capture_run_input(manager, span, *, query, agent_config, model_configs, history=None,
                      context_items=None, attachments=None, app_version=None, core_type=None):
    """Keep the user query separate from authorized execution snapshots."""
    if not local_capture_enabled(manager) or span is None:
        return
    try:
        availability = {}
        configuration = _configuration({'agent_config': agent_config, 'model_configs': model_configs}, availability)
        safe_config = json.loads(safe_local_content(configuration))
        canonical = json.dumps(safe_config, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
        body = {'effective_config': safe_config,
                'context': {'history': _dto(history), 'context_items': _dto(context_items)},
                'attachments': _dto(attachments)}
        body['availability'] = availability
        attributes = {
            'nexent.local.input.value': safe_local_content(query),
            'nexent.local.nexent.run.snapshot': safe_local_content(body),
            'nexent.config_fingerprint_version': 1,
            'nexent.config_fingerprint': hashlib.sha256(canonical.encode()).hexdigest(),
            'nexent.core_adapter_version': 1,
            'nexent.trajectory.schema_version': 1,
            'nexent.availability.connection': 'redacted',
        }
        packages = {'sdk_version': 'nexent'}
        agent = configuration['agent_config']
        core = recorded_core(core_type) or (recorded_core(agent.get('agent_core')) if isinstance(agent, dict) else None)
        if core is not None:
            attributes['nexent.core_type'] = core
            packages['core_version'] = CORE_PACKAGES[core]
        for field, package in packages.items():
            try:
                attributes[f'nexent.{field}'] = version(package)
            except PackageNotFoundError:
                attributes[f'nexent.availability.{field}'] = 'unsupported'
        if app_version is not None:
            attributes['nexent.app_version'] = str(app_version)
        else:
            attributes['nexent.availability.app_version'] = 'not_captured'
        span.set_attributes(attributes)
    except Exception:
        _gap(span, 'input')


def capture_run_result(manager, span, *, outcome, result=None, failure=None, lang="en"):
    """Record the worker outcome and the explicit public answer from the completed run."""
    local = local_capture_enabled(manager)
    if span is None or (not local and outcome != "failed"):
        return
    status = {'stopped': 'cancelled', 'completed': 'completed', 'failed': 'failed'}.get(outcome, 'interrupted')
    try:
        attributes = {'nexent.business_status': status, 'nexent.cancelled': status == 'cancelled'}
        if status == 'failed':
            error = result.error if isinstance(result, RunResult) and result.status == 'failed' else None
            try:
                reason = worker_failure_reason(failure, error, lang)
                if reason:
                    attributes['nexent.agent.failure_reason'] = reason
            except Exception:
                _gap(span, 'agent.failure_reason')
            if (local and error is not None and error.category == 'INVALID_TOOL_ARGUMENTS' and error.scope == 'protocol'
                    and error.message_source == 'system' and error.diagnostic_code in TOOL_ARGUMENT_REASON_CODES
                    and valid_diagnostic_name(error.request_id)):
                attributes.update({
                    'nexent.local.nexent.terminal.request_id': error.request_id,
                    'nexent.local.nexent.terminal.error_category': error.category,
                    'nexent.local.nexent.terminal.diagnostic_code': error.diagnostic_code,
                })
            if local and isinstance(failure, ModelOutputProtocolExhaustedError):
                from nexent.core.agents.cores.smolagents.output_protocol import ModelOutputProtocolError

                cause = failure.__cause__
                rejected = (
                    getattr(cause, "trajectory_rejection", None) if isinstance(cause, ModelOutputProtocolError) else None
                )
                if (isinstance(rejected, tuple) and len(rejected) == 2 and valid_diagnostic_name(rejected[0])
                        and isinstance(rejected[1], str) and rejected[1] in ACTION_REASON_CODES):
                    attributes.update({
                        "nexent.local.nexent.terminal.request_id": rejected[0],
                        "nexent.local.nexent.terminal.error_category": "INVALID_ACTION",
                        "nexent.local.nexent.terminal.diagnostic_code": rejected[1],
                    })
        span.set_attributes(attributes)
    except Exception:
        _gap(span, 'business_status')
    if (status == 'completed' and isinstance(result, RunResult) and result.final_content
            and result.end_reason != 'awaiting_input'):
        set_local_span_content(span, 'output', result.final_content)


def capture_context_values(manager, span, *, before=None, after=None, evidence=None):
    """Retain the actual before/after values; estimates are never provider usage."""
    if not local_capture_enabled(manager) or span is None:
        return
    try:
        attributes = {'nexent.token_measurement_origin': 'estimate'}
        if before is not None:
            attributes['input.value'] = safe_local_content(_dto(before))
        if after is not None:
            attributes['output.value'] = safe_local_content(_dto(after))
        if evidence is not None:
            attributes['nexent.context.evidence'] = safe_local_content(_dto(evidence))
        span.set_attributes(attributes)
    except Exception:
        _gap(span, 'context')


def capture_context_assembly(method):
    """Place compression model calls under a local context operation with safe errors."""
    @wraps(method)
    def captured(*args, **kwargs):
        from . import get_monitoring_manager

        manager = get_monitoring_manager()
        if not local_capture_enabled(manager):
            return method(*args, **kwargs)
        try:
            span = manager.tracer.start_span(
                'context.assemble', attributes={'nexent.local_only': True, 'openinference.span.kind': 'CHAIN'},
            )
        except Exception:
            _gap(trace.get_current_span(), 'context')
            return method(*args, **kwargs)
        started = time.perf_counter()
        try:
            with trace.use_span(span, record_exception=False, set_status_on_exception=False):
                try:
                    result = method(*args, **kwargs)
                except BaseException as error:
                    try:
                        span.set_status(Status(StatusCode.ERROR, type(error).__name__))
                        span.set_attribute('nexent.business_status', 'failed')
                    except Exception:
                        _gap(span, 'context')
                    raise
                capture_context_values(manager, span, after=result.messages, evidence=result.evidence)
                try:
                    span.add_event('context.compacted' if result.evidence.compression_attempted else 'context.updated')
                except Exception:
                    _gap(span, 'context')
                return result
        finally:
            try:
                span.set_attributes(duration_attributes(started, time.perf_counter()))
                span.end()
            except Exception:
                _gap(trace.get_current_span(), 'context')
    return captured


def capture_current_context_input(before):
    """Capture projected items before adaptive compaction mutates the selected representation."""
    from . import get_monitoring_manager

    manager = get_monitoring_manager()
    if local_capture_enabled(manager):
        capture_context_values(manager, trace.get_current_span(), before=before)


def tool_capture_attributes(manager, tool, observer=None):
    """Bind the executing implementation and observer identity to the local tool node."""
    if not local_capture_enabled(manager):
        return {}
    try:
        definition = {field: _dto(getattr(tool, field, None))
                      for field in ('name', 'description', 'inputs', 'output_type')}
        attributes = {
            'nexent.local.tool.definition': safe_local_content(definition),
            'nexent.local.tool.implementation': f'{type(tool).__module__}.{type(tool).__qualname__}',
            'nexent.availability.tool.implementation_version': 'unsupported',
        }
        call_id = getattr(observer, 'current_tool_call_id', None)
        if isinstance(call_id, str) and call_id:
            attributes['nexent.local.nexent.call_id'] = call_id
        return attributes
    except Exception:
        return {'nexent.trajectory.gap': True, 'nexent.availability.tool.definition': 'serialization_failed'}
