# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Normalize Northbound attachment descriptors before compiling a run."""

from os.path import basename
from typing import Any, Dict, List, Optional

from nexent.multi_modal.utils import parse_s3_url


def normalize_northbound_attachments(
    attachments: Optional[List[Any]],
    user_id: str,
    tenant_id: str,
    *, validate_urls_access, get_file_url, get_file_size_from_minio, build_proxy_url,
) -> Optional[List[Dict[str, Any]]]:
    """Convert northbound attachment references into internal minio_files objects.

    Supports two formats:
    1. List of S3 URL strings (backward compatible): ["s3://nexent/...", "/nexent/...", "attachments/..."]
    2. List of attachment objects (full metadata): [{"object_name": "...", "name": "...", ...}]
    """
    if attachments is None:
        return None
    if not isinstance(attachments, list):
        raise ValueError("attachments must be an array")

    normalized_files: List[Dict[str, Any]] = []
    for attachment in attachments:
        # Handle dict format (full attachment object)
        if isinstance(attachment, dict):
            # Use the attachment dict directly, just ensure required fields
            normalized_file = {
                "object_name": attachment.get("object_name", ""),
                "name": attachment.get("name", basename(attachment.get("object_name", ""))),
                "type": attachment.get("type", "file"),
                "size": attachment.get("size", 0),
                "url": attachment.get("url", ""),
                "description": attachment.get("description", ""),
            }
            # Add presigned_url if available, or generate one if we have object_name
            if "presigned_url" in attachment:
                normalized_file["presigned_url"] = attachment["presigned_url"]
            elif normalized_file.get("object_name"):
                try:
                    presigned_result = get_file_url(object_name=normalized_file["object_name"], expires=86400)
                    if presigned_result.get("success") and presigned_result.get("url"):
                        normalized_file["presigned_url"] = build_proxy_url(presigned_result["url"])
                except Exception:
                    pass
            normalized_files.append(normalized_file)
            continue

        # Handle string format (S3 URL)
        if not isinstance(attachment, str) or not attachment.strip():
            raise ValueError("attachments must contain non-empty S3 URLs or object paths")

        attachment_url = attachment.strip()

        # Support multiple URL formats:
        # 1. s3://nexent/attachments/xxx.md
        # 2. /nexent/attachments/xxx.md
        # 3. attachments/xxx.md (relative path)
        if attachment_url.startswith("s3://"):
            try:
                _, object_name = parse_s3_url(attachment_url)
            except ValueError as exc:
                raise ValueError(f"Invalid S3 URL format: {attachment_url}") from exc
            validate_url = attachment_url
        elif attachment_url.startswith("/nexent/"):
            object_name = attachment_url[len("/nexent/"):]
            validate_url = f"s3://nexent/{object_name}"
        elif attachment_url.startswith("attachments/") or attachment_url.startswith("nexent/"):
            object_name = attachment_url
            validate_url = f"s3://nexent/{object_name}"
        else:
            raise ValueError(f"Invalid attachment format: {attachment_url}. Expected s3:// URL, /nexent/ path, or attachments/ path")

        try:
            validate_urls_access([validate_url], user_id, tenant_id)
            presigned_result = get_file_url(object_name=object_name, expires=86400)
        except PermissionError as exc:
            detail = str(exc)
            if "Invalid S3 URL format" in detail:
                raise ValueError(detail) from exc
            raise PermissionError(detail) from exc

        # Get file size from MinIO
        try:
            file_size = get_file_size_from_minio(object_name)
        except Exception:
            file_size = 0

        # Build frontend-compatible minio_files format
        file_name = basename(object_name.rstrip("/"))
        normalized_file = {
            "object_name": object_name,
            "name": file_name,
            "type": "file",
            "size": file_size,
            # Use relative URL format matching frontend: /nexent/{object_name}
            "url": f"/nexent/{object_name}",
            "description": "",
        }
        # Use MCP proxy URL for presigned_url (same as frontend format)
        if presigned_result.get("success") and presigned_result.get("url"):
            normalized_file["presigned_url"] = build_proxy_url(presigned_result["url"])
        normalized_files.append(normalized_file)

    return normalized_files
