# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management imports for shared Agent output presentation."""

from infrastructure.agent_output.stream import (
    AssistantMessageProjection as AssistantMessageProjection,
    bind_execution_result_unit as bind_execution_result_unit,
    finalize_buffered_unit_fragments as finalize_buffered_unit_fragments,
    finalize_execution_result_units as finalize_execution_result_units,
    is_stream_unit_continuation as is_stream_unit_continuation,
    logger as logger,
    remove_answer_only_steps as remove_answer_only_steps,
    resolve_answer_completion as resolve_answer_completion,
    rollback_model_attempt_units as rollback_model_attempt_units,
    safe_agent_stream_error_chunk as safe_agent_stream_error_chunk,
    serialize_stream_unit_content as serialize_stream_unit_content,
)
