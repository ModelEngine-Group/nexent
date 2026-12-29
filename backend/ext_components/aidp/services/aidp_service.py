# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
AIDP Service Layer
Handles API calls to AIDP for paginated knowledge base listing.
"""
import json
import logging
from datetime import datetime, timezone
from typing import Annotated, Any, Dict, List, Literal
from urllib.parse import quote, urljoin

import httpx
from nexent.utils.http_client_manager import http_client_manager
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    ValidationError,
    model_validator,
)

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from ext_components.aidp.services.aidp_client import (
    _AIDP_DOWNLOAD_TIMEOUT_SECONDS,
    _AIDP_READ_TIMEOUT_SECONDS,
    _aidp_headers,
    _build_list_query,
    _get_channels_path,
    _get_doc_history_path,
    _get_knowledge_files_path,
    _get_list_path,
    _get_ocr_annotate_path,
    _get_retrieval_path,
    _normalize_upstream_error,
    _raise_aidp_http_error,
    _request_with_retry,
    _resolve_aidp_folder_id,
    _resolve_tenant_id,
    _response_error,
    _validate_params,
)


logger = logging.getLogger("aidp_service")


def _extract_upload_failures(response: httpx.Response) -> List[Dict[str, str]]:
    """Extract per-file upload failures from AIDP's structured error body."""
    try:
        payload = response.json()
    except (TypeError, ValueError):
        return []

    if not isinstance(payload, dict):
        return []
    error = payload.get("error")
    if not isinstance(error, dict):
        return []
    raw_details = error.get("details")
    if not isinstance(raw_details, list):
        return []

    fallback_reason = _normalize_upstream_error(error.get("message")) or "Upload failed"
    failures: List[Dict[str, str]] = []
    for item in raw_details:
        if not isinstance(item, dict):
            continue
        file_name = _normalize_upstream_error(item.get("file_name"))
        reason_zh = _normalize_upstream_error(item.get("reason_zh"))
        reason_en = _normalize_upstream_error(item.get("reason_en"))
        if not file_name or not (reason_zh or reason_en):
            continue
        failures.append(
            {
                "file_name": file_name,
                "reason_zh": reason_zh or reason_en or fallback_reason,
                "reason_en": reason_en or reason_zh or fallback_reason,
            }
        )
    return failures


def _timestamp_to_iso(value: Any) -> str | None:
    """Convert a numeric Unix timestamp (seconds or milliseconds) to ISO-8601 UTC.

    Returns None for genuine "no timestamp" inputs only:
      - ``None``
      - empty string (AIDP occasionally returns ``""`` for unset fields)
      - literal ``False`` (distinct from numeric zero)

    Numeric zero (``0`` or ``0.0``) is treated as the Unix epoch — a valid
    timestamp that AIDP can return for legacy rows or placeholder records.
    The ``is`` identity checks (rather than ``==``) are deliberate:
    ``0 == False`` evaluates to True in Python because ``bool`` is a
    subclass of ``int``, which would silently drop legitimate epoch
    timestamps if we used equality comparison here.
    """
    if value is None or value == "" or value is False:
        return None
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return None
    # Millisecond timestamps (13+ digits) common in some AIDP responses
    if ts > 10_000_000_000:
        ts = ts / 1000
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _document_with_name(raw: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(raw)
    # AIDP may list ``file_name`` without the extension and report the
    # extension in ``file_type``; retrieval filters on the extension-bearing
    # ``original_file_name``. Keep the upstream field when present, and do not
    # append a second suffix when ``file_name`` already carries one.
    if not out.get("original_file_name"):
        name = str(out.get("file_name") or "").strip()
        file_type = str(out.get("file_type") or "").strip()
        if name:
            has_suffix = "." in name.rsplit("/", 1)[-1]
            out["original_file_name"] = (
                name if has_suffix or not file_type else f"{name}.{file_type}"
            )
    return out


def _normalize_aidp_doc(raw: Dict[str, Any]) -> Dict[str, Any]:
    """KnowledgeFiles and Folders supply upload time and file update time."""
    out = _document_with_name(raw)
    out["created_at"] = _timestamp_to_iso(raw.get("first_upload_time"))
    out["updated_at"] = _timestamp_to_iso(raw.get("update_time"))
    return out


def _normalize_history_doc(raw: Dict[str, Any]) -> Dict[str, Any]:
    """History uses task timestamps and its own string status."""
    out = _document_with_name(raw)
    out["created_at"] = _timestamp_to_iso(raw.get("start_time"))
    out["updated_at"] = _timestamp_to_iso(raw.get("updated_at"))
    return out


def fetch_aidp_knowledge_bases_impl(
    server_url: str,
    api_key: str,
    page: int = 1,
    page_size: int = 10,
    keyword: str | None = None,
) -> Dict[str, Any]:
    """Fetch a single page from AIDP API (simple passthrough).

    ``keyword`` is forwarded to AIDP as an optional server-side filter.
    """
    return _normalize_response(_fetch_kb_page(server_url, api_key, page, page_size, keyword))


def _fetch_kb_page(
    server_url: str,
    api_key: str,
    page: int,
    page_size: int,
    keyword: str | None,
) -> dict[str, Any]:
    """Read one catalog page from AIDP."""
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key)

    list_path = f"{_get_list_path()}{_build_list_query(page, page_size, keyword)}"
    list_url = urljoin(f"{normalized_url}/", list_path)
    logger.info("Fetching AIDP knowledge bases from %s", list_url)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        response = _request_with_retry(
            lambda: client.get(list_url, headers=headers),
            context="list-kbs",
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise AppException(
                ErrorCode.AIDP_SERVICE_ERROR,
                "Unexpected AIDP knowledge base response format",
            )
        return result
    except httpx.RequestError as e:
        logger.exception("AIDP request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        logger.exception(
            "AIDP API HTTP error: %s, status_code: %s",
            e,
            e.response.status_code,
        )
        if e.response.status_code in (401, 403):
            raise AppException(
                ErrorCode.AIDP_AUTH_ERROR,
                f"AIDP authentication failed: {str(e)}",
            )
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            f"AIDP API HTTP error {e.response.status_code}: {str(e)}",
        )
    except ValueError as e:
        logger.exception("Failed to parse AIDP API response: %s", e)
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            f"Failed to parse AIDP API response: {str(e)}",
        )


def _apply_kms_config(item: dict[str, Any]) -> None:
    """Read ingestion settings from kms_config_str for both cards and details."""
    encoded = item.get("kms_config_str")
    if not encoded:
        return
    try:
        kms = json.loads(encoded)
    except (TypeError, ValueError):
        logger.warning("Failed to parse kms_config_str for KB %s", item.get("kds_id"))
        return
    if not isinstance(kms, dict):
        return
    for key in ("chunk_token_num", "chunk_overlap_num", "embedding_model", "caption_enable", "chunk_mode"):
        if key in kms:
            item[key] = kms[key]
    # File summary switches may be stored on the KB itself or in its ingestion config.
    for key in ("summary_enable", "summary_model", "summary_preview", "sensitive_intercept_enable"):
        if key in kms and key not in item:
            item[key] = kms[key]


def _normalize_response(raw: Dict[str, Any]) -> Dict[str, Any]:
    """The permission registry and FusionSearch use string IDs, including "0"."""
    for item in raw["value"]:
        item["kds_id"] = str(item["kds_id"])
        _apply_kms_config(item)
    return raw


def fetch_all_aidp_knowledge_bases_impl(
    server_url: str,
    api_key: str,
    keyword: str | None = None,
) -> Dict[str, Any]:
    """Read all pages of the catalog, preserving upstream order."""
    page_size = 100
    max_pages = 1000
    keyword = (keyword or "").strip()
    items: dict[str, dict] = {}
    for page in range(1, max_pages + 1):
        result = fetch_aidp_knowledge_bases_impl(server_url, api_key, page, page_size, keyword)
        if result["total_count"] > page_size * max_pages:
            break
        for item in result["value"]:
            items.setdefault(item["kds_id"], item)
        # A short page ends the list even if the server supplies a stale link.
        if len(result["value"]) < page_size or not result["next_link"]:
            return {"value": list(items.values()), "total_count": len(items), "next_link": None}
    raise AppException(
        ErrorCode.AIDP_RESPONSE_ERROR,
        f"AIDP knowledge base pagination exceeded {max_pages} pages",
    )


_GRAPH_PROMPT_MAX_CHARS = 4096

_GraphToggle = Literal["是", "否"]


class AidpGraphConfig(BaseModel):
    """Creation-time graph configuration in AIDP's string wire format."""

    model_config = ConfigDict(extra="forbid")

    domain: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    retrieve_subgraph_hop: Literal["1", "2", "3"]
    no_think_mode: _GraphToggle
    prompt_language: Literal["中文", "英文"]
    prompt_text: str = Field(..., min_length=1, max_length=_GRAPH_PROMPT_MAX_CHARS)
    synonym_merge_enable: _GraphToggle
    disambiguation_enable: _GraphToggle
    llm_model_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1)
    ]


class AidpGraphConfigUpdate(BaseModel):
    """Partial graph edit with native JSON types; only edited fields are set."""

    model_config = ConfigDict(extra="forbid", strict=True)

    llm_model_name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] | None
    ) = None
    retrieve_subgraph_hop: Annotated[StrictInt, Field(ge=1, le=3)] | None = None
    no_think_mode: StrictBool | None = None
    synonym_merge_enable: StrictBool | None = None
    disambiguation_enable: StrictBool | None = None

    @model_validator(mode="after")
    def reject_explicit_nulls(self):
        nulls = sorted(
            name for name in self.model_fields_set if getattr(self, name) is None
        )
        if nulls:
            raise ValueError(f"graph parameters must not be null: {', '.join(nulls)}")
        return self


def _graph_validation_error(error: ValidationError) -> AppException:
    return AppException(
        ErrorCode.COMMON_PARAMETER_INVALID,
        "Invalid graph configuration",
        details={
            "errors": [
                {
                    "loc": list(item.get("loc") or ()),
                    "msg": item.get("msg", ""),
                    "type": item.get("type", ""),
                }
                for item in error.errors()
            ]
        },
    )


def _serialize_graph_config(config: Dict[str, Any]) -> str:
    """Validate a structured graph configuration and serialize it for AIDP.

    Domain validity is deliberately NOT enforced here: the frontend sources
    domain choices from the live AIDP graph template, so a fixed backend
    whitelist would reject newly added AIDP domains. AIDP remains the
    authority on whether a domain is supported. The result is the JSON string
    AIDP expects in ``graph_config``; the frontend never builds that string
    itself.
    """
    try:
        validated = AidpGraphConfig.model_validate(config)
    except ValidationError as error:
        raise _graph_validation_error(error) from error
    return validated.model_dump_json()


def serialize_graph_config_update(updates: Dict[str, Any]) -> str:
    """Serialize only edited fields. AIDP merges them into the existing graph config."""
    try:
        validated = AidpGraphConfigUpdate.model_validate(updates)
    except ValidationError as error:
        raise _graph_validation_error(error) from error

    edited = validated.model_dump(exclude_unset=True)
    result: Dict[str, str] = {}
    if "llm_model_name" in edited:
        result["llm_model_name"] = edited["llm_model_name"]
    if "retrieve_subgraph_hop" in edited:
        result["retrieve_subgraph_hop"] = str(edited["retrieve_subgraph_hop"])
    for key in ("no_think_mode", "synonym_merge_enable", "disambiguation_enable"):
        if key in edited:
            result[key] = "是" if edited[key] else "否"
    return json.dumps(result, ensure_ascii=False)


def _prepare_create_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Convert validated creation settings into the AIDP request format."""
    result = dict(payload)
    if not result["caption_enable"]:
        result["vlm_model"] = ""
    if result["is_exist_graph"]:
        graph_config = result.get("graph_config")
        if not isinstance(graph_config, dict):
            raise AppException(ErrorCode.COMMON_PARAMETER_INVALID, "Graph configuration is required")
        result["graph_config"] = _serialize_graph_config(graph_config)
    else:
        result.pop("graph_config", None)
    return result


def create_aidp_kb_impl(
    server_url: str,
    api_key: str,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    """Create a new knowledge base via AIDP API."""
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key)

    # Convert the validated request into the upstream representation.
    full_payload = _prepare_create_payload(payload)

    create_url = urljoin(f"{normalized_url}/", _get_list_path())
    logger.info("Creating AIDP knowledge base at %s with payload=%s", create_url, full_payload)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=60.0,
            verify_ssl=False,
        )
        response = client.put(create_url, headers=headers, json=full_payload)

        if response.status_code >= 400:
            # Log the full AIDP response body so we can see exactly what
            # the remote service is complaining about. httpx's own
            # HTTPStatusError only carries URL + status, so this body
            # dump is the most valuable diagnostic for 500s and other
            # non-2xx codes. api_key is intentionally omitted to prevent
            # credential leakage even in masked form.
            logger.warning(
                "AIDP create KB failed: url=%s status=%d api_key=*** body=%s",
                create_url,
                response.status_code,
                response.text[:3000],
            )

        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "Unexpected AIDP create response format",
            )
        return result
    except httpx.RequestError as e:
        logger.exception("AIDP request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        # Preserve AIDP's business code (e.g. 1022 for a duplicate name) so
        # the UI can distinguish a rejected request from an outage.
        _raise_aidp_http_error(e, "create KB")
    except ValueError as e:
        logger.exception("Failed to parse AIDP API response: %s", e)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP API response: {str(e)}",
        )


def get_aidp_kb_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
) -> Dict[str, Any]:
    """Get details of a specific knowledge base."""
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key)

    get_path = f"{_get_list_path()}/{kds_id}"
    get_url = urljoin(f"{normalized_url}/", get_path)
    logger.info("Getting AIDP knowledge base from %s", get_url)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        response = _request_with_retry(
            lambda: client.get(get_url, headers=headers),
            context="get-kb-detail",
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "Unexpected AIDP knowledge base response format",
            )
        _apply_kms_config(result)
        if "create_time" in result:
            result["created_at"] = _timestamp_to_iso(result["create_time"])
        return result
    except httpx.RequestError as e:
        logger.exception("AIDP request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        logger.exception(
            "AIDP API HTTP error: %s, status_code: %s",
            e,
            e.response.status_code,
        )
        if e.response.status_code in (401, 403):
            raise AppException(
                ErrorCode.AIDP_AUTH_ERROR,
                f"AIDP authentication failed: {str(e)}",
            )
        if e.response.status_code == 429:
            raise AppException(
                ErrorCode.AIDP_RATE_LIMIT,
                f"AIDP rate limit exceeded: {str(e)}",
            )
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            f"AIDP API HTTP error {e.response.status_code}: {str(e)}",
        )
    except ValueError as e:
        logger.exception("Failed to parse AIDP API response: %s", e)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP API response: {str(e)}",
        )


def update_aidp_kb_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    """Update a knowledge base via AIDP API."""
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key)

    update_path = f"{_get_list_path()}/{kds_id}"
    update_url = urljoin(f"{normalized_url}/", update_path)
    logger.info("Updating AIDP knowledge base at %s", update_url)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=60.0,
            verify_ssl=False,
        )
        response = client.patch(update_url, headers=headers, json=payload)
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "Unexpected AIDP update response format",
            )
        return result
    except httpx.RequestError as e:
        logger.exception("AIDP request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        logger.exception(
            "AIDP API HTTP error: %s, status_code: %s",
            e,
            e.response.status_code,
        )
        if e.response.status_code in (401, 403):
            raise AppException(
                ErrorCode.AIDP_AUTH_ERROR,
                f"AIDP authentication failed: {str(e)}",
            )
        if e.response.status_code == 429:
            raise AppException(
                ErrorCode.AIDP_RATE_LIMIT,
                f"AIDP rate limit exceeded: {str(e)}",
            )
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            f"AIDP API HTTP error {e.response.status_code}: {str(e)}",
        )
    except ValueError as e:
        logger.exception("Failed to parse AIDP API response: %s", e)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP API response: {str(e)}",
        )


def delete_aidp_kb_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
) -> bool:
    """Delete a knowledge base via AIDP API.

    A 404 response means the KB is already gone upstream (orphan cleanup),
    which satisfies the delete intent: report success so the caller proceeds
    with local permission cleanup instead of failing the whole operation.
    """
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key)

    delete_path = f"{_get_list_path()}/{kds_id}"
    delete_url = urljoin(f"{normalized_url}/", delete_path)
    logger.info("Deleting AIDP knowledge base at %s", delete_url)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=60.0,
            verify_ssl=False,
        )
        response = client.delete(delete_url, headers=headers)
        response.raise_for_status()
    except httpx.RequestError as e:
        logger.exception("AIDP request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        logger.exception(
            "AIDP API HTTP error: %s, status_code: %s",
            e,
            e.response.status_code,
        )
        if e.response.status_code in (401, 403):
            raise AppException(
                ErrorCode.AIDP_AUTH_ERROR,
                f"AIDP authentication failed: {str(e)}",
            )
        if e.response.status_code == 429:
            raise AppException(
                ErrorCode.AIDP_RATE_LIMIT,
                f"AIDP rate limit exceeded: {str(e)}",
            )
        if e.response.status_code == 404:
            logger.warning(
                "AIDP knowledge base %s already absent upstream (404); "
                "treating delete as success",
                kds_id,
            )
        else:
            raise AppException(
                ErrorCode.AIDP_SERVICE_ERROR,
                f"AIDP API HTTP error {e.response.status_code}: {str(e)}",
            )

    return True


def upload_aidp_docs_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    files: List[Any],
    target_folder: str | None = None,
    relative_paths: List[str] | None = None,
) -> Dict[str, Any]:
    """Upload documents to a knowledge base via AIDP API.

    ``target_folder`` is the public Nexent path. The new AIDP contract names
    the multipart field ``target_folder_path`` and also accepts
    ``target_folder_id``. ``relative_paths`` entries are directories, not file
    paths; the proxy route converts the frontend's file-relative paths before
    calling this function. Omitting relative_paths keeps the upload flat in the
    target folder.
    """
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key, content_type=False)

    upload_path = f"{_get_knowledge_files_path(kds_id)}/Upload"
    upload_url = urljoin(f"{normalized_url}/", upload_path)
    logger.info("Uploading documents to AIDP knowledge base at %s", upload_url)

    form_data = None
    if target_folder is not None:
        target_folder_id = _resolve_aidp_folder_id(
            server_url, api_key, kds_id, target_folder
        )
        form_data = {
            "target_folder_path": target_folder,
            "target_folder_id": target_folder_id,
        }
        if relative_paths:
            form_data["relative_paths"] = relative_paths

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=120.0,
            verify_ssl=False,
        )
        # httpx files= expects: [(field_name, (filename, file_obj, content_type)), ...]
        # Previously incorrectly passed [(filename, file_obj, content_type), ...]
        # which caused "too many values to unpack (expected 2)" at httpx level.
        file_tuples = [
            ("files", (f.filename, f.file, f.content_type or "application/octet-stream"))
            for f in files
        ]
        response = client.post(
            upload_url,
            headers=headers,
            files=file_tuples,
            data=form_data,
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "Unexpected AIDP upload response format",
            )
        return result
    except httpx.RequestError as e:
        logger.exception("AIDP request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        upload_failures = _extract_upload_failures(e.response)
        if upload_failures:
            logger.warning(
                "AIDP rejected %d uploaded file(s) with structured reasons, status_code=%s",
                len(upload_failures),
                e.response.status_code,
            )
            return {
                "summary": {
                    "total": len(files),
                    "success": 0,
                    "failed": len(upload_failures),
                },
                "success_list": [],
                "failed_list": upload_failures,
            }

        upstream_reason = _response_error(e.response).reason
        if upstream_reason is None:
            # Upload keeps AIDP's bilingual `detail.reason_zh/reason_en`
            # contract instead of the generic `error` envelope.
            try:
                upload_error = e.response.json()
            except (TypeError, ValueError):
                upload_error = None
            if isinstance(upload_error, dict):
                detail = upload_error.get("detail")
                if isinstance(detail, dict):
                    upstream_reason = _normalize_upstream_error(detail.get("reason_zh")) or _normalize_upstream_error(
                        detail.get("reason_en")
                    )
        logger.exception(
            "AIDP API HTTP error: %s, status_code: %s, upstream_reason=%s",
            e,
            e.response.status_code,
            upstream_reason or "unavailable",
        )
        details = {
            "upstream_status": e.response.status_code,
            "upstream_reason": upstream_reason,
        }
        if e.response.status_code in (401, 403):
            raise AppException(
                ErrorCode.AIDP_AUTH_ERROR,
                upstream_reason or f"AIDP authentication failed: {str(e)}",
                details=details,
            )
        if e.response.status_code == 429:
            raise AppException(
                ErrorCode.AIDP_RATE_LIMIT,
                upstream_reason or f"AIDP rate limit exceeded: {str(e)}",
                details=details,
            )
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            upstream_reason or f"AIDP API HTTP error {e.response.status_code}: {str(e)}",
            details=details,
        )
    except ValueError as e:
        logger.exception("Failed to parse AIDP API response: %s", e)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP API response: {str(e)}",
        )


def remove_aidp_docs_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    file_uuids: List[str],
) -> Dict[str, Any]:
    """Remove one or more documents from an AIDP knowledge base."""
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key)
    remove_path = f"{_get_list_path()}/{kds_id}/KnowledgeFiles/Remove"
    remove_url = urljoin(f"{normalized_url}/", remove_path)
    logger.info("Removing %d AIDP documents from %s", len(file_uuids), remove_url)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        response = _request_with_retry(
            lambda: client.post(
                remove_url,
                headers=headers,
                json={"file_uuids": file_uuids},
            ),
            context=f"remove-docs:{kds_id}",
        )
        response.raise_for_status()
        result = response.json()
        return result
    except httpx.RequestError as e:
        logger.exception("AIDP document removal request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        _raise_aidp_http_error(e, "document removal")
    except ValueError as e:
        logger.exception("Failed to parse AIDP document removal response: %s", e)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP API response: {str(e)}",
        )


def retry_aidp_docs_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    retry_file_info: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Retry one or more failed AIDP knowledge files using the documented array body."""
    normalized_url = _validate_params(server_url, api_key)
    headers = _aidp_headers(api_key)
    retry_path = f"{_get_list_path()}/{kds_id}/KnowledgeFiles/Retry"
    retry_url = urljoin(f"{normalized_url}/", retry_path)
    logger.info("Retrying %d AIDP documents for KB %s", len(retry_file_info), kds_id)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        response = _request_with_retry(
            lambda: client.post(
                retry_url,
                headers=headers,
                json={"retry_file_info": retry_file_info},
            ),
            context=f"retry-docs:{kds_id}",
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "Unexpected AIDP document retry response format",
            )
        return result
    except httpx.RequestError as e:
        logger.exception("AIDP document retry request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        _raise_aidp_http_error(e, "document retry")
    except ValueError as e:
        logger.exception("Failed to parse AIDP document retry response: %s", e)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP API response: {str(e)}",
        )


async def stream_aidp_doc_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    file_uuid: str,
) -> httpx.Response:
    """Open a streaming response for one AIDP document."""
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key)
    download_path = f"{_get_list_path()}/{kds_id}/KnowledgeFiles/Download"
    download_url = urljoin(f"{normalized_url}/", download_path)
    logger.info("Downloading AIDP document %s from %s", file_uuid, download_url)

    response: httpx.Response | None = None
    try:
        client = http_client_manager.get_async_client(
            base_url=normalized_url,
            timeout=_AIDP_DOWNLOAD_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        response = await client.send(
            client.build_request(
                "POST",
                download_url,
                headers=headers,
                json={"file_uuid": file_uuid},
            ),
            stream=True,
        )
        if response.status_code >= 400:
            await response.aread()
        response.raise_for_status()
        return response
    except httpx.RequestError as e:
        if response is not None:
            await response.aclose()
        logger.exception("AIDP document download request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        if response is not None:
            await response.aclose()
        _raise_aidp_http_error(e, "document download")


async def stream_aidp_preview_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    file_uuid: str,
) -> httpx.Response:
    """Open the AIDP preview stream for one document.

    AIDP answers this endpoint with the original bytes for the formats it can
    render itself (docx/xlsx/pptx/pdf/txt) and with a PDF conversion for every
    other format. The served name therefore does not always match the uploaded
    one, and the caller reads it from the ``X-File-Name`` response header to
    pick a renderer.
    """
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key, content_type=False)
    preview_path = _get_ocr_annotate_path(kds_id, file_uuid)
    preview_url = urljoin(f"{normalized_url}/", preview_path)
    logger.info("Previewing AIDP document %s from %s", file_uuid, preview_url)

    response: httpx.Response | None = None
    try:
        client = http_client_manager.get_async_client(
            base_url=normalized_url,
            timeout=_AIDP_DOWNLOAD_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        response = await client.send(
            client.build_request("GET", preview_url, headers=headers),
            stream=True,
        )
        if response.status_code >= 400:
            await response.aread()
        response.raise_for_status()
        return response
    except httpx.RequestError as e:
        if response is not None:
            await response.aclose()
        # ``logger.exception`` already records the traceback.
        logger.exception("AIDP document preview request failed")
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {e!s}",
        )
    except httpx.HTTPStatusError as e:
        if response is not None:
            await response.aclose()
        _raise_aidp_http_error(e, "document preview")


def count_aidp_docs_impl(server_url: str, api_key: str, kds_id: str) -> int:
    """Get total document count in a KB via AIDP POST .../Count endpoint.

    Mirrors the KB Count API pattern. Endpoint:
        POST /KnowledgeBase/Tenants/{tenant}/KnowledgeBases/{kdsId}/KnowledgeFiles/Count
    Body: (empty)
    Response: {"count": <int>}

    AIDP's document list endpoint does NOT return a true total count (its
    `total_count` field is the current page count, not the global total),
    so we must use this dedicated Count API to get the accurate number.
    """
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key)

    count_path = f"{_get_list_path()}/{kds_id}/KnowledgeFiles/Count"
    count_url = urljoin(f"{normalized_url}/", count_path)
    logger.info("Counting AIDP documents in KB %s from %s", kds_id, count_url)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        # Body is empty per AIDP contract; use content=b"" to send an explicit
        # empty POST (httpx may skip the body otherwise).
        response = _request_with_retry(
            lambda: client.post(count_url, headers=headers, content=b""),
            context=f"count-docs:{kds_id}",
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "Unexpected AIDP doc count response format",
            )
        count = result.get("count")
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "AIDP doc Count API response must contain a non-negative integer count",
            )
        return count
    except httpx.RequestError as e:
        logger.exception("AIDP request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        logger.exception(
            "AIDP API HTTP error: %s, status_code: %s",
            e,
            e.response.status_code,
        )
        if e.response.status_code in (401, 403):
            raise AppException(
                ErrorCode.AIDP_AUTH_ERROR,
                f"AIDP authentication failed: {str(e)}",
            )
        if e.response.status_code == 429:
            raise AppException(
                ErrorCode.AIDP_RATE_LIMIT,
                f"AIDP rate limit exceeded: {str(e)}",
            )
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            f"AIDP API HTTP error {e.response.status_code}: {str(e)}",
        )
    except ValueError as e:
        logger.exception("Failed to parse AIDP API response: %s", e)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP API response: {str(e)}",
        )


def list_aidp_docs_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    page: int = 1,
    page_size: int = 10,
    keyword: str | None = None,
) -> Dict[str, Any]:
    """List documents in a knowledge base via AIDP API."""
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key)

    list_path = f"{_get_list_path()}/{kds_id}/KnowledgeFiles?page={page}&page_size={page_size}"
    if keyword:
        list_path += f"&keyword={quote(keyword, safe='')}"
    list_url = urljoin(f"{normalized_url}/", list_path)
    logger.info("Listing AIDP documents from %s", list_url)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        response = _request_with_retry(
            lambda: client.get(list_url, headers=headers),
            context=f"list-docs:{kds_id}",
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "Unexpected AIDP document list response format",
            )
        # Normalize each document item so the frontend receives `created_at`
        # (ISO string) instead of AIDP's raw `first_upload_time` timestamp.
        value = result.get("value")
        if isinstance(value, list):
            result["value"] = [
                _normalize_aidp_doc(item) if isinstance(item, dict) else item
                for item in value
            ]
        return result
    except httpx.RequestError as e:
        logger.exception("AIDP request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        logger.exception(
            "AIDP API HTTP error: %s, status_code: %s",
            e,
            e.response.status_code,
        )
        if e.response.status_code in (401, 403):
            raise AppException(
                ErrorCode.AIDP_AUTH_ERROR,
                f"AIDP authentication failed: {str(e)}",
            )
        if e.response.status_code == 429:
            raise AppException(
                ErrorCode.AIDP_RATE_LIMIT,
                f"AIDP rate limit exceeded: {str(e)}",
            )
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            f"AIDP API HTTP error {e.response.status_code}: {str(e)}",
        )
    except ValueError as e:
        logger.exception("Failed to parse AIDP API response: %s", e)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP API response: {str(e)}",
        )


# ==================== Knowledge-file history (all-status listing) ====================

def select_aidp_channel(
    channels: List[Dict[str, Any]], kds_id: str,
) -> Dict[str, str] | None:
    """Use the first usable channel assigned to this knowledge base."""
    for channel in channels:
        if str(channel["dst_kds_id"]) == kds_id and channel["fs_id"] and channel["src_dir"]:
            return {"fs_id": channel["fs_id"], "src_dir": channel["src_dir"]}
    return None


def list_aidp_channels_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    tenant_id: str | None = None,
) -> Dict[str, Any]:
    """List the ingestion pipelines feeding one knowledge base via AIDP API.

    Endpoint: ``GET /KnowledgeBase/Tenants/{tenant}/KnowledgeBases/{kds_id}/Channels``
    Response: ``{"value": [{"dst_kds_id": ..., "fs_id": ..., "src_dir": ...}, ...]}``
    """
    normalized_url = _validate_params(server_url, api_key)
    if not isinstance(kds_id, str) or not kds_id.strip():
        raise AppException(
            ErrorCode.AIDP_CONFIG_INVALID,
            "AIDP channel listing requires a non-empty knowledge base id",
        )

    headers = _aidp_headers(api_key)

    channels_path = _get_channels_path(kds_id, tenant_id)
    channels_url = urljoin(f"{normalized_url}/", channels_path)
    logger.info("Listing AIDP channels from %s", channels_url)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        response = _request_with_retry(
            lambda: client.get(channels_url, headers=headers),
            context="list-channels",
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or not isinstance(result.get("value"), list):
            raise AppException(ErrorCode.AIDP_RESPONSE_ERROR, "Invalid AIDP channels response")
        return result
    except httpx.RequestError as e:
        logger.exception("AIDP request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        logger.exception(
            "AIDP API HTTP error: %s, status_code: %s",
            e,
            e.response.status_code,
        )
        if e.response.status_code in (401, 403):
            raise AppException(
                ErrorCode.AIDP_AUTH_ERROR,
                f"AIDP authentication failed: {str(e)}",
            )
        if e.response.status_code == 429:
            raise AppException(
                ErrorCode.AIDP_RATE_LIMIT,
                f"AIDP rate limit exceeded: {str(e)}",
            )
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            f"AIDP API HTTP error {e.response.status_code}: {str(e)}",
        )
    except ValueError as e:
        logger.exception("Failed to parse AIDP API response: %s", e)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP API response: {str(e)}",
        )


def list_aidp_doc_history_impl(
    server_url: str,
    api_key: str,
    fs_id: str,
    dir_path: str,
    kds_id: str,
    tenant_id: str | None = None,
    page: int = 1,
    page_size: int | None = None,
    status: int | None = None,
    keyword: str | None = None,
) -> Dict[str, Any]:
    """List a page of a channel directory regardless of processing status.

    Endpoint: ``POST /KnowledgeBase/Tenants/{tenant}/KnowledgeBases/{kds_id}/KnowledgeFiles/History``
    Body: ``{"fs_id": <str>, "dir_path": <str>, "page": <int>}``
    Response: ``{"value": [<document with status>, ...]}``

    Unlike ``list_aidp_docs_impl`` this returns files that are still being
    chunked/embedded (``PROCESSING``) or that failed (``FAILED``), which is what
    lets the UI show an upload immediately instead of only after ingestion.

    The endpoint is paginated (``page`` is one-based) and supports filtering by
    status and file-name keyword, allowing callers to request only the page the
    user is viewing.
    """
    normalized_url = _validate_params(server_url, api_key)
    normalized_page = page if isinstance(page, int) and page > 0 else 1

    if not isinstance(kds_id, str) or not kds_id.strip():
        raise AppException(
            ErrorCode.AIDP_CONFIG_INVALID,
            "AIDP file history requires a non-empty knowledge base id",
        )
    normalized_fs_id = fs_id.strip() if isinstance(fs_id, str) else ""
    normalized_dir_path = dir_path.strip() if isinstance(dir_path, str) else ""
    if not normalized_fs_id or not normalized_dir_path:
        raise AppException(
            ErrorCode.AIDP_CONFIG_INVALID,
            "AIDP file history requires a non-empty fs_id and dir_path",
        )

    headers = _aidp_headers(api_key)

    history_path = _get_doc_history_path(kds_id, tenant_id)
    history_url = urljoin(f"{normalized_url}/", history_path)
    logger.info(
        "Listing AIDP knowledge-file history from %s (fs_id=%s, dir_path=%s)",
        history_url,
        normalized_fs_id,
        normalized_dir_path,
    )

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        response = _request_with_retry(
            lambda: client.post(
                history_url,
                headers=headers,
                json={
                    "fs_id": normalized_fs_id,
                    "dir_path": normalized_dir_path,
                    "page": normalized_page,
                    **({"page_size": page_size} if isinstance(page_size, int) and page_size > 0 else {}),
                    **({"status": status} if isinstance(status, int) and not isinstance(status, bool) else {}),
                    **({"keyword": keyword.strip()} if isinstance(keyword, str) and keyword.strip() else {}),
                },
            ),
            context=f"list-doc-history:{normalized_fs_id}",
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or not isinstance(result.get("value"), list):
            raise AppException(ErrorCode.AIDP_RESPONSE_ERROR, "Invalid AIDP history response")
        result["value"] = [_normalize_history_doc(item) for item in result["value"]]
        return result
    except httpx.RequestError as e:
        logger.exception("AIDP request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        logger.exception(
            "AIDP API HTTP error: %s, status_code: %s",
            e,
            e.response.status_code,
        )
        if e.response.status_code in (401, 403):
            raise AppException(
                ErrorCode.AIDP_AUTH_ERROR,
                f"AIDP authentication failed: {str(e)}",
            )
        if e.response.status_code == 429:
            raise AppException(
                ErrorCode.AIDP_RATE_LIMIT,
                f"AIDP rate limit exceeded: {str(e)}",
            )
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            f"AIDP API HTTP error {e.response.status_code}: {str(e)}",
        )
    except ValueError as e:
        logger.exception("Failed to parse AIDP API response: %s", e)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP API response: {str(e)}",
        )


# AIDP ModelService endpoint for listing applicable models.
def _get_models_path(tenant_id: str | None = None) -> str:
    """Build the tenant-scoped model service API path."""
    return f"/ModelService/Tenants/{_resolve_tenant_id(tenant_id)}/Service"


def _is_kb_applicable(model: Dict[str, Any]) -> bool:
    """Return True if an AIDP model is applicable to the KnowledgeBase application.

    The ``application`` field can be:
      - the string "All" (applicable to every app, including KnowledgeBase)
      - a string like "KnowledgeBase"
      - a list like ["KnowledgeBase", "..."]
      - the list ["All"] (treated as universal)
      - None / missing (excluded — safer to skip than guess)
    """
    app_val = model.get("application")
    if not app_val:
        return False
    if isinstance(app_val, str):
        return app_val.lower() == "all" or app_val == "KnowledgeBase"
    if isinstance(app_val, list):
        return "All" in app_val or "KnowledgeBase" in app_val
    return False


def list_aidp_models_impl(
    server_url: str,
    api_key: str,
    service: str = "llm",
    app: str = "KnowledgeBase",
) -> Dict[str, Any]:
    """Fetch available models from AIDP ModelService.

    Queries ``GET /ModelService/Tenants/{tenant_id}/Service?service=<service>&app=<app>``
    and post-filters the response to only include models whose ``application``
    field matches ``All`` or the requested ``app`` (AIDP's query parameter is
    advisory; it does not enforce filtering on its own).

    Returns:
        {
          "service": <str>,
          "app": <str>,
          "models": [ { "model_name": str, ... }, ... ],
          "total_count": int,
        }
    """
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key)

    models_path = f"{_get_models_path()}?app={quote(app, safe='')}"
    if service:
        models_path += f"&service={quote(service, safe='')}"
    models_url = urljoin(f"{normalized_url}/", models_path.lstrip("/"))
    logger.info("Fetching AIDP models from %s", models_url)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=60.0,
            verify_ssl=False,
        )
        response = _request_with_retry(
            lambda: client.get(models_url, headers=headers),
            context=f"list-models:service={service},app={app}",
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "Unexpected AIDP models response format",
            )
        raw_models = result.get("models")
        if not isinstance(raw_models, list):
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "AIDP models response: 'models' field is not a list",
            )
        filtered = [
            m for m in raw_models
            if isinstance(m, dict) and _is_kb_applicable(m)
        ]
        return {
            "service": service,
            "app": app,
            "models": filtered,
            "total_count": len(filtered),
        }
    except httpx.RequestError as e:
        logger.exception("AIDP models request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP models API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        logger.exception(
            "AIDP models API HTTP error: %s, status_code: %s",
            e,
            e.response.status_code,
        )
        if e.response.status_code in (401, 403):
            raise AppException(
                ErrorCode.AIDP_AUTH_ERROR,
                f"AIDP authentication failed: {str(e)}",
            )
        if e.response.status_code == 429:
            raise AppException(
                ErrorCode.AIDP_RATE_LIMIT,
                f"AIDP rate limit exceeded: {str(e)}",
            )
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            f"AIDP models API HTTP error {e.response.status_code}: {str(e)}",
        )
    except ValueError as e:
        logger.exception("Failed to parse AIDP models response: %s", e)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP models response: {str(e)}",
        )


def get_aidp_graph_template_impl(
    server_url: str, api_key: str, language: str = "chinese",
) -> Dict[str, Any]:
    """Read the live graph parameter defaults, constraints and domain templates."""
    normalized_url = _validate_params(server_url, api_key)
    url = urljoin(f"{normalized_url}/", f"{_get_list_path()}/GraphConfigTemplate?language={language}")
    logger.info("Fetching AIDP graph template from %s", url)
    headers = _aidp_headers(api_key, content_type=False)
    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url, timeout=_AIDP_READ_TIMEOUT_SECONDS, verify_ssl=False,
        )
        response = _request_with_retry(
            lambda: client.get(url, headers=headers),
            context="graph-template",
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or not isinstance(result.get("value"), list):
            raise AppException(ErrorCode.AIDP_RESPONSE_ERROR, "Unexpected AIDP graph template response")
        return result
    except httpx.RequestError as exc:
        logger.exception("AIDP graph template request failed")
        raise AppException(ErrorCode.AIDP_CONNECTION_ERROR, "AIDP graph template request failed") from exc
    except httpx.HTTPStatusError as exc:
        _raise_aidp_http_error(exc, "graph template")
    except ValueError as exc:
        logger.exception("Failed to parse AIDP graph template response")
        raise AppException(ErrorCode.AIDP_RESPONSE_ERROR, "Invalid AIDP graph template JSON") from exc


def fusion_search_impl(
    server_url: str,
    api_key: str,
    tenant_id: str | None = None,
    query: str = "",
    kds_list: list[str] | None = None,
    search_method: str = "hybrid_search",
    top_k: int = 3,
    score_threshold: float = 0.0,
    reranking_enable: bool = True,
    rewrite_enable: bool = False,
    related_search_enable: bool = False,
    multi_modal: bool = False,
) -> list[dict[str, Any]]:
    """Run one FusionSearch retrieval against AIDP and return raw hit records.

    Mirrors the SDK ``AidpSearchTool`` wire contract so server-side callers
    (evaluation case generation) retrieve through the same channel as agents.
    Records come back as ``{title, text, score, file_url, chunk_type, ...}``.
    """
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key)
    payload = {
        "query": query,
        "kds_list": [str(kds_id) for kds_id in kds_list],
        "search_method": search_method,
        "reranking_enable": reranking_enable,
        "rewrite_enable": rewrite_enable,
        "related_search_enable": related_search_enable,
        "score_threshold": score_threshold,
        "top_k": top_k,
        "multi_modal": multi_modal,
    }
    retrieval_url = urljoin(f"{normalized_url}/", _get_retrieval_path(tenant_id))

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        response = _request_with_retry(
            lambda: client.post(retrieval_url, headers=headers, json=payload),
            context="fusion-search",
        )
        response.raise_for_status()
        result = response.json()
    except httpx.RequestError as e:
        logger.exception("AIDP fusion search request failed")
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP fusion search request failed: {e!s}",
        )
    except httpx.HTTPStatusError as e:
        _raise_aidp_http_error(e, "fusion search")
    except ValueError as e:
        logger.exception("Failed to parse AIDP fusion search response")
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP fusion search response: {e!s}",
        )

    records = result.get("result", []) if isinstance(result, dict) else []
    if not isinstance(records, list):
        logger.warning("AIDP fusion search returned non-list result field")
        return []
    return records
