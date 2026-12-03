# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validate and sign run-owned output object names for public responses."""

import logging

from contracts.constants.environment import NORTHBOUND_EXTERNAL_URL
from infrastructure.object_storage.client import minio_client
from infrastructure.object_storage.read_access import build_attachment_proxy_url

logger = logging.getLogger(__name__)


def is_run_output_object(object_name: str | None, user_id: str, run_id: str) -> bool:
    """Match a canonical object produced in this signed run's output prefix."""
    if not isinstance(object_name, str) or "\\" in object_name:
        return False
    parts = object_name.split("/")
    return len(parts) > 4 and parts[:4] == ["workspace", user_id.strip(), run_id, "outputs"] and all(
        part not in ("", ".", "..") for part in parts
    )


def enrich_file_uploads_with_presigned_urls(
    upload_results: list[dict],
    expires: int = 86400,
) -> list[dict]:
    """Add short-lived northbound URLs to response metadata without mutating tool results."""
    enriched_results: list[dict] = []
    for result in upload_results:
        enriched_result = dict(result)
        object_name = str(result.get("object_name") or "").strip()
        if object_name and not enriched_result.get("presigned_url"):
            try:
                success, url = minio_client.get_file_url(object_name=object_name, expires=expires)
                if success and url:
                    enriched_result["presigned_url"] = build_attachment_proxy_url(url, NORTHBOUND_EXTERNAL_URL)
                else:
                    logger.warning(
                        "Failed to generate presigned URL object_name=%s error=%s",
                        object_name,
                        url if not success else None,
                    )
            except Exception:
                logger.exception(
                    "Failed to enrich file upload with presigned URL object_name=%s",
                    object_name,
                )
        enriched_results.append(enriched_result)
    return enriched_results


def transform_skill_files_to_standard_format(upload_results: list[dict]) -> list[dict]:
    """Transform skill upload results to the frontend attachment format."""
    attachments = []
    for result in upload_results:
        attachment = {
            "object_name": result.get("object_name", ""),
            "name": result.get("file_name", result.get("name", "")),
            "type": "file",
            "size": result.get("file_size", result.get("size", 0)),
            "url": result.get("url", ""),
            "description": "",
        }
        if result.get("presigned_url"):
            attachment["presigned_url"] = result["presigned_url"]
        attachments.append(attachment)
    return attachments
