# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Elasticsearch Application Interface Module

This module provides REST API interfaces for interacting with Elasticsearch, including index management, document
operations, and search functionality.
Main features include:
1. Index creation, deletion, and querying
2. Document indexing, deletion, and searching
3. Support for multiple search methods: exact search, semantic search, and hybrid search
4. Health check interface
"""

from infrastructure.rdb.model_records import get_model_by_model_id
import json
import logging
from typing import Any, Optional

from contracts.constants.environment import ES_API_KEY, ES_HOST
from contracts.knowledge import VectorDatabaseType
from agentos.knowledge_chunk_projection import PUBLIC_CHUNK_FIELDS
from infrastructure.vdb.client import create_datamate_core, create_elasticsearch_core
from management.db.knowledge_base.repository import get_knowledge_record
from management.services.model.resolver import (
    get_embedding_model_by_id,
)
from nexent.vector_database.base import VectorDatabaseCore
from management.services.knowledge_base.providers.configuration import datamate_configuration_url


class KnowledgeBaseNeedsModelConfigError(Exception):
    """Exception raised when a knowledge base needs an embedding model to be configured."""

    def __init__(self, index_name: str, message: str = None):
        self.index_name = index_name
        self.message = (
            message
            or f"Knowledge base '{index_name}' needs an embedding model to be configured"
        )
        super().__init__(self.message)


def get_embedding_model_by_index_name(
    tenant_id: str, index_name: str
) -> tuple[Optional[Any], Optional[int], dict]:
    """
    Get the embedding model for a knowledge base by its index_name.

    Args:
        tenant_id: Tenant ID
        index_name: The index name of the knowledge base

    Returns:
        Tuple of (embedding model instance or None, model_id or None, metadata dict)
        metadata contains: {
            "status": str,           # "ok" | "needs_config" | "error"
            "needs_update": bool,    # Whether the database needs to be updated
            "update_info": dict,     # Fields to update if needs_update is True
            "message": str           # Status message
        }

    Design principles:
        - Force explicit configuration: model_id must be explicitly set by user
        - No auto-fix: never automatically use tenant default model
        - Clear error guidance: return needs_config status for user action
    """
    try:
        knowledge_record = get_knowledge_record(
            {
                "index_name": index_name,
                "tenant_id": tenant_id,
                "include_asset_owner_assets": True,
            }
        )

        if not knowledge_record:
            return (
                None,
                None,
                {
                    "status": "error",
                    "needs_update": False,
                    "message": f"Knowledge base '{index_name}' not found",
                },
            )

        model_id = knowledge_record.get("embedding_model_id")

        # Case 1: model_id exists and is valid, use it
        if model_id:
            model, _ = get_embedding_model_by_id(tenant_id, model_id)
            if model:
                return (
                    model,
                    model_id,
                    {
                        "status": "ok",
                        "needs_update": False,
                        "message": "Embedding model found",
                    },
                )
            # Model ID exists but model not found - fall through to error
            logger.warning(
                f"Model ID {model_id} specified for index '{index_name}' but model not found"
            )

        # Case 2: model_id does not exist or is invalid
        # Design principle: Force explicit configuration, no auto-fix
        # Return needs_config to guide user to select a model
        embedding_model_name = knowledge_record.get("embedding_model_name")
        if embedding_model_name:
            # Has model_name but no valid model_id (legacy data)
            logger.warning(
                f"Index '{index_name}' has embedding_model_name but no valid model_id, needs explicit configuration"
            )
        else:
            # No model configured at all
            logger.error(f"Index '{index_name}' has no embedding model configured")

        return (
            None,
            None,
            {
                "status": "needs_config",
                "needs_update": False,
                "message": f"No embedding model configured for knowledge base '{index_name}'. Please select a model.",
            },
        )

    except Exception as e:
        logger.warning(f"Failed to get embedding model for index {index_name}: {e}")
        return None, None, {"status": "error", "needs_update": False, "message": str(e)}


ALLOWED_CHUNK_FIELDS = PUBLIC_CHUNK_FIELDS

# Configure logging
logger = logging.getLogger("vectordatabase_service")

_QUOTA_LIMIT_UNSET = object()


def get_vector_db_core(
    db_type: VectorDatabaseType = VectorDatabaseType.ELASTICSEARCH,
    tenant_id: Optional[str] = None,
) -> VectorDatabaseCore:
    """
    Return a VectorDatabaseCore implementation based on the requested type.

    Args:
        db_type: Target vector database provider. Defaults to Elasticsearch.
        tenant_id: Tenant ID for configuration lookup (required for DataMate).

    Returns:
        VectorDatabaseCore: Concrete vector database implementation.

    Raises:
        ValueError: If the requested database type is not supported.
    """
    if db_type == VectorDatabaseType.ELASTICSEARCH:
        return create_elasticsearch_core(host=ES_HOST, api_key=ES_API_KEY)

    if db_type == VectorDatabaseType.DATAMATE:
        if tenant_id:
            datamate_url = datamate_configuration_url(tenant_id)
            if not datamate_url:
                raise ValueError(f"DataMate URL not configured for tenant {tenant_id}")
            return create_datamate_core(base_url=datamate_url)
        else:
            raise ValueError("tenant_id must be provided for DataMate")

    raise ValueError(f"Unsupported vector database type: {db_type}")


def _rethrow_or_plain(exc: Exception) -> None:
    """
    If the exception message is a JSON dict with error_code, re-raise that JSON as-is.
    Otherwise, re-raise the original string (no additional nesting/context).
    """
    msg = str(exc)
    try:
        parsed = json.loads(msg)
    except Exception:
        raise Exception(msg)

    if isinstance(parsed, dict) and parsed.get("error_code"):
        raise Exception(json.dumps(parsed, ensure_ascii=False))

    raise Exception(msg)


def embedding_model_status(index_name: str, tenant_id: str):
    # Get the knowledge base record by index_name
    knowledge_record = get_knowledge_record(
        {
            "index_name": index_name,
            "tenant_id": tenant_id,
            "include_asset_owner_assets": True,
        }
    )

    if not knowledge_record:
        return None

    # Check if model_id exists
    model_id = knowledge_record.get("embedding_model_id")
    embedding_model_name = knowledge_record.get("embedding_model_name")

    # Get model info if model_id exists
    model_info = None
    if model_id:
        model = get_model_by_model_id(model_id, tenant_id)
        if model:
            model_info = {
                "model_id": model.get("model_id"),
                "model_name": model.get("model_name"),
                "display_name": model.get("display_name"),
                "model_type": model.get("model_type"),
            }

    # Determine status
    if model_id and model_info:
        status = "configured"
        message = f"Embedding model '{model_info.get('display_name', model_info.get('model_name'))}' is configured"
        needs_config = False
    elif embedding_model_name:
        # Has model name but no model_id (legacy data)
        status = "legacy"
        message = "This knowledge base was created with an older version. Please select an embedding model to ensure proper functionality."
        needs_config = True
    else:
        # No model configured at all
        status = "missing"
        message = "No embedding model configured. Please select an embedding model."
        needs_config = True

    # Get actual internal index_name from the database record
    actual_index_name = knowledge_record.get("index_name")

    return {
        "status": status,
        "needs_config": needs_config,
        "index_name": actual_index_name,
        "knowledge_name": knowledge_record.get("knowledge_name"),
        "model_id": model_id,
        "embedding_model_name": embedding_model_name,
        "model_info": model_info,
        "message": message,
    }
