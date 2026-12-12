# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
AIDP Service Layer
Handles API calls to AIDP for paginated knowledge base listing.
"""
import json
import logging
import math
import time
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
    _extract_upstream_error,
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
        file_name = _normalize_upstream_error(item.get("file_name") or item.get("filename"))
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














def _get_file_archive_path(
    kds_id: str, file_uuid: str, tenant_id: str | None = None
) -> str:
    """Build the knowledge-base scoped ingestion-archive API path.

    Unlike the file actions that carry the file in the request body
    (``History``/``Retry``/``Remove``/``Download``), AIDP addresses one
    archived file in the path
    (``.../KnowledgeBases/{kds_id}/KnowledgeFiles/{file_uuid}/Archive``).
    """
    return (
        f"/KnowledgeBase/Tenants/{_resolve_tenant_id(tenant_id)}"
        f"/KnowledgeBases/{kds_id}/KnowledgeFiles/{file_uuid}/Archive"
    )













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


# AIDP wraps list payloads in ``value`` (the shape every established endpoint in
# this adapter returns). The remaining keys cover builds that put the items
# behind a transport envelope, and a bare array is accepted as-is, so a renamed
# wrapper cannot silently turn a populated list into "nothing returned".
_AIDP_LIST_KEYS = ("value", "data", "result", "records", "items", "list")


def _extract_list_payload(payload: Any) -> list | None:
    """Return the item list carried by an AIDP list response, if there is one.

    ``None`` means the response does not carry a list at all, which callers
    report as an unexpected response format instead of degrading into an empty
    result that looks like "no data upstream".
    """
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return None
    for key in _AIDP_LIST_KEYS:
        candidate = payload.get(key)
        if isinstance(candidate, list):
            return candidate
    return None


def _timestamp_or_iso(value: Any) -> str | None:
    """Return an ISO-8601 string for a Unix timestamp or an already-ISO value.

    AIDP spells the creation time two ways: the document listing reports
    ``first_upload_time`` / ``create_time`` as Unix seconds, while the
    knowledge-file history already sends the canonical ``created_at`` as an ISO
    string. Both spellings have to survive normalization, otherwise the history
    rows lose a column the listing rows keep.
    """
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            float(text)
        except ValueError:
            # Already an ISO-8601 string: keep it verbatim.
            return text
        value = text
    return _timestamp_to_iso(value)


# Spellings AIDP uses for a document timestamp, in priority order. The history
# endpoint sends the canonical ``created_at``, the listing reports the upload
# stamp, and ``update_time`` closes the chain because a file AIDP has not
# finished registering yet reports no creation time at all — for a freshly
# uploaded file the update stamp is the moment it was accepted, which beats
# leaving the column empty.
_CREATED_AT_KEYS = ("first_upload_time", "create_time", "created_at", "update_time")
_UPDATED_AT_KEYS = ("update_time", "updated_at")


def _first_reported(raw: Dict[str, Any], keys: tuple[str, ...]) -> Any:
    """Return the first value ``raw`` reports for ``keys``, skipping blanks.

    ``None``, an empty string and ``False`` all mean "not reported": AIDP sends
    any of them for unset fields. Treating the blank spelling as a value would
    shadow the next key in the chain, which is how an empty ``create_time`` hid a
    populated ``created_at`` and left the creation time null.
    """
    for key in keys:
        value = raw.get(key)
        if value is None or value == "" or value is False:
            continue
        return value
    return None


def _normalize_aidp_doc(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Map an AIDP document item to the shape the frontend expects.

    AIDP spells the timestamps several ways: the document listing reports
    ``first_upload_time`` / ``create_time`` as Unix seconds, while the
    knowledge-file history already sends the canonical ``created_at`` as an ISO
    string, and either side may send an unset field as ``""``. Both spellings
    therefore have to be accepted, and blank ones skipped, so a history row keeps
    the creation time instead of losing it here. All other fields are carried
    through unchanged.
    """
    out = dict(raw)
    out["created_at"] = _timestamp_or_iso(_first_reported(raw, _CREATED_AT_KEYS))
    out["updated_at"] = _timestamp_or_iso(_first_reported(raw, _UPDATED_AT_KEYS))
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




def _normalize_doc_status(value: Any) -> str | None:
    """Normalize an AIDP file status to its canonical upper-case token.

    AIDP's string status is the authority; numeric ``1``-``6`` values are kept
    as a fallback for deployments that still return the previous contract.
    Normalizing strings here means the frontend can compare against one form
    regardless of upstream spelling. ``None`` is returned for missing/blank
    values so callers can tell "no status reported" apart from a real status.
    Plain integers map to their decimal string so a numeric status is kept
    instead of being dropped; other non-string values are ignored.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip():
        return value.strip().upper()
    return None


# Deployments spell the per-file processing status differently, so it is read
# through aliases like the channel fields further down (``_CHANNEL_*_KEYS``).
# Only the forms actually observed are listed; adding one here is enough to
# support another deployment.
_HISTORY_STATUS_KEYS = (
    "status",
    "file_status",
    "fileStatus",
    "file_state",
    "doc_status",
)


def _extract_doc_status(raw: Dict[str, Any]) -> str | None:
    """Return the first recognized file status carried by ``raw``.

    The canonical ``status`` wins, then the observed aliases in order, so a
    deployment that renames the field keeps working without a code change.
    """
    for key in _HISTORY_STATUS_KEYS:
        status = _normalize_doc_status(raw.get(key))
        if status is not None:
            return status
    return None


def _normalize_history_doc(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Map an AIDP knowledge-file history item to the frontend document shape.

    The history payload carries the same identity fields as the document list
    (``file_ino_no`` / ``file_name`` / ``file_size`` / ``file_type`` /
    ``first_upload_time``) plus a processing status. Whatever field the upstream
    used, the value is re-emitted under the canonical ``status`` key so the
    frontend only has to read one field. A blank or missing upstream status is
    dropped rather than forwarded as whitespace, so callers can treat "no status
    reported" as a single state.
    """
    out = _normalize_aidp_doc(raw)
    status = _extract_doc_status(raw)
    if status is None:
        out.pop("status", None)
    else:
        out["status"] = status
    return out


def _warn_when_history_status_unreadable(items: List[Any], fs_id: str) -> None:
    """Log the payload shape when no history item carries a usable status.

    The processing status is the reason the history endpoint is used at all: a
    payload whose status field we cannot read renders as a column of dashes, so
    the keys of a sample item are logged to make the real field name
    discoverable from the service log instead of leaving the gap invisible.
    """
    item_dicts = [item for item in items if isinstance(item, dict)]
    if not item_dicts or any("status" in item for item in item_dicts):
        return
    logger.warning(
        "AIDP file history for fs_id=%s returned %d item(s) with no readable status; "
        "sample keys=%s",
        fs_id,
        len(item_dicts),
        sorted(item_dicts[0].keys()),
    )


def _parse_stage_metric_map(value: Any, *, context: str) -> Dict[str, float]:
    """Parse one AIDP stage metric field into a name -> number mapping.

    AIDP sends ``stage_durations`` (seconds) and ``stage_progresses``
    (percentages) as JSON **strings**, while deployments have also been
    observed to send an already-decoded mapping. Invalid entries are skipped
    one at a time: a single bad stage must not discard the rest of the archive
    record, and an unparsable string degrades to an empty mapping instead of
    failing the request.
    """
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return {}
        try:
            value = json.loads(text)
        except ValueError:
            logger.warning("AIDP %s is not valid JSON; stage metrics ignored", context)
            return {}
    if not isinstance(value, dict):
        if value is not None and value != "":
            logger.warning("AIDP %s is not a mapping; stage metrics ignored", context)
        return {}
    metrics: Dict[str, float] = {}
    for raw_name, raw_value in value.items():
        name = str(raw_name).strip()
        if not name or isinstance(raw_value, bool):
            continue
        try:
            number = float(raw_value)
        except (TypeError, ValueError):
            logger.warning("AIDP %s skipped non-numeric stage %r", context, name)
            continue
        if not math.isfinite(number) or number < 0:
            logger.warning(
                "AIDP %s skipped invalid stage %r value %r", context, name, raw_value
            )
            continue
        metrics[name] = number
    return metrics


def _normalize_archive_payload(
    data: Dict[str, Any], *, kds_id: str, file_uuid: str
) -> Dict[str, Any]:
    """Return an AIDP archive payload with its stage metrics safely parsed.

    Every other archive field is carried through unchanged: AIDP owns the
    file identity, timestamps and failure reason, and the UI reads them
    verbatim. ``total_duration`` is normalized to a non-negative number of
    seconds, or ``None`` when upstream did not report a usable value.
    """
    context = f"archive ({kds_id}/{file_uuid})"
    out = dict(data)
    out["stage_durations"] = _parse_stage_metric_map(
        data.get("stage_durations"), context=f"{context} stage_durations"
    )
    out["stage_progresses"] = _parse_stage_metric_map(
        data.get("stage_progresses"), context=f"{context} stage_progresses"
    )
    raw_total = data.get("total_duration")
    total: float | None = None
    if not isinstance(raw_total, bool):
        try:
            candidate = float(raw_total)
        except (TypeError, ValueError):
            candidate = None
        if candidate is not None and math.isfinite(candidate) and candidate >= 0:
            total = candidate
    out["total_duration"] = total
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
        return _normalize_response(result)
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


def _normalize_response(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Map AIDP API response fields to the canonical {value, total_count, next_link} shape."""
    items = (
        raw.get("value")
        if raw.get("value") is not None
        else raw.get("data")
        if raw.get("data") is not None
        else raw.get("items")
        if raw.get("items") is not None
        else raw.get("knowledge_bases")
        if raw.get("knowledge_bases") is not None
        else []
    )
    total_keys = ("total_count", "total", "totalRecords", "count")
    total = next((raw.get(k) for k in total_keys if raw.get(k) is not None), None)
    next_link = raw.get("next_link") or raw.get("next") or None
    return {
        "value": items,
        "total_count": total,
        "next_link": next_link,
    }


def _kb_matches_keyword(item: Dict[str, Any], keyword: str) -> bool:
    """Return whether a KB row carries ``keyword`` in its name or description.

    Only used as the fallback for AIDP builds that ignore the server-side
    filter, so plain case-insensitive substring semantics are enough — the
    upstream match set is always trusted when the upstream actually narrowed.
    """
    needle = keyword.lower()
    for field in ("kds_name", "name", "description"):
        value = item.get(field)
        if isinstance(value, str) and needle in value.lower():
            return True
    return False


def fetch_all_aidp_knowledge_bases_impl(
    server_url: str,
    api_key: str,
    keyword: str | None = None,
) -> Dict[str, Any]:
    """Fetch every AIDP knowledge-base page using the dedicated Count API.

    The list response does not expose a reliable global count and its
    ``next_link`` may contain a sentinel tenant. The Count endpoint determines
    the number of pages, and every list request uses the configured tenant.
    Duplicate resources are removed by ``kds_id`` while preserving their
    first-seen order.

    ``keyword`` is forwarded to every list call so AIDP filters server-side.
    The Count API has no keyword support, so the page count is deliberately
    derived from the unfiltered total: AIDP returns the matching subset on the
    earliest pages and empty pages afterwards, which this loop tolerates. The
    caller therefore still receives every match.

    A build that ignores ``keyword`` answers with the whole catalog instead. That
    is detected after the loop (the collected set is not narrower than the
    reported total) and the keyword is then applied locally, so a search cannot
    silently return the unfiltered list.
    """
    normalized_url = _validate_params(server_url, api_key)
    normalized_keyword = (keyword or "").strip()
    page_size = 100
    started_at = time.perf_counter()
    count_started_at = time.perf_counter()
    total_count = count_aidp_kbs_impl(normalized_url, api_key)
    count_ms = (time.perf_counter() - count_started_at) * 1000
    if total_count <= 0:
        logger.info(
            "AIDP KB catalog timing: total_ms=%.1f count_ms=%.1f list_ms=0.0 "
            "reported_total=0 pages=0 accumulated=0",
            (time.perf_counter() - started_at) * 1000,
            count_ms,
        )
        return {"value": [], "total_count": 0, "next_link": None}

    total_pages = (total_count + page_size - 1) // page_size
    max_pages = 1000
    if total_pages > max_pages:
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"AIDP knowledge base pagination exceeded {max_pages} pages",
        )

    headers = _aidp_headers(api_key)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )

        all_items: List[Any] = []
        seen_kds_ids: set[str] = set()
        list_started_at = time.perf_counter()

        for current_page in range(1, total_pages + 1):
            page_path = (
                f"{_get_list_path()}"
                f"{_build_list_query(current_page, page_size, keyword)}"
            )
            current_url = urljoin(f"{normalized_url}/", page_path)

            logger.info(
                "Fetching AIDP KBs — page %d/%d from %s",
                current_page,
                total_pages,
                current_url,
            )

            response = _request_with_retry(
                lambda: client.get(current_url, headers=headers),
                context=f"list-kbs-all:page{current_page}",
            )
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict):
                raise AppException(
                    ErrorCode.AIDP_SERVICE_ERROR,
                    "Unexpected AIDP knowledge base response format",
                )

            page_items = (
                result.get("value")
                if result.get("value") is not None
                else result.get("data")
                if result.get("data") is not None
                else result.get("items")
                if result.get("items") is not None
                else result.get("knowledge_bases")
                if result.get("knowledge_bases") is not None
                else []
            )
            if not isinstance(page_items, list):
                page_items = []

            for item in page_items:
                if not isinstance(item, dict):
                    all_items.append(item)
                    continue
                raw_kds_id = item.get("kds_id") or item.get("id")
                if raw_kds_id is None:
                    all_items.append(item)
                    continue
                kds_id = str(raw_kds_id)
                if kds_id in seen_kds_ids:
                    continue
                seen_kds_ids.add(kds_id)
                all_items.append(item)

        accumulated_count = len(all_items)
        result_count = accumulated_count
        if normalized_keyword and accumulated_count >= total_count:
            # The upstream answered a keyword request with the entire catalog, so
            # this AIDP build ignores the parameter. Narrow locally instead of
            # reporting an unfiltered list as a search result: every KB has
            # already been fetched above, so the match set stays complete.
            all_items = [
                item
                for item in all_items
                if _kb_matches_keyword(item, normalized_keyword)
            ]
            result_count = len(all_items)
            logger.info(
                "AIDP returned the full catalog (%d of %d reported KBs) for keyword %r; "
                "applied the local name/description filter -> %d match(es)",
                accumulated_count,
                total_count,
                normalized_keyword,
                result_count,
            )
        list_ms = (time.perf_counter() - list_started_at) * 1000
        logger.info(
            "AIDP KB catalog timing: total_ms=%.1f count_ms=%.1f list_ms=%.1f "
            "reported_total=%d pages=%d accumulated=%d",
            (time.perf_counter() - started_at) * 1000,
            count_ms,
            list_ms,
            total_count,
            total_pages,
            accumulated_count,
        )

        return {
            "value": all_items,
            "total_count": result_count,
            "next_link": None,
        }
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


# ==================== New CRUD Service Functions ====================


def count_aidp_kbs_impl(server_url: str, api_key: str) -> int:
    """Get total count of knowledge bases via AIDP POST .../Count endpoint.

    AIDP's list endpoint does NOT return a total count, so we must call the
    dedicated Count API: POST /KnowledgeBases/0/Count with {"is_personal": 0}.
    """
    normalized_url = _validate_params(server_url, api_key)

    headers = _aidp_headers(api_key)

    count_path = f"{_get_list_path()}/0/Count"
    count_url = urljoin(f"{normalized_url}/", count_path)
    logger.info("Counting AIDP knowledge bases from %s", count_url)

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        response = _request_with_retry(
            lambda: client.post(count_url, headers=headers, json={"is_personal": 0}),
            context="count-kbs",
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "Unexpected AIDP count response format",
            )
        return int(result.get("count") or 0)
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


def merge_graph_config_update(current: Dict[str, Any], updates: Dict[str, Any]) -> str:
    """Serialize a partial graph-config edit for the AIDP PATCH endpoint.

    ``updates`` carries native-typed values for the five editable fields
    (bool toggles, int hop count, str model name). Only the **edited** fields
    are converted to AIDP string format ("是"/"否" toggles, string hop) and
    placed in the returned JSON string - AIDP's PATCH performs a partial
    merge on ``graph_config``, so sending only the changed field(s) is the
    correct and safe approach. Sending unedited fields (even modifiable ones)
    can cause AIDP to reject the update with HTTP 500. The ``current``
    parameter is accepted for signature compatibility but intentionally not
    merged into the result.
    """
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
        # Normalize timestamps to ISO-8601 strings so the frontend receives
        # ``created_at`` / ``updated_at`` uniformly (mirrors the doc-level
        # normalizer in ``_normalize_aidp_doc``). AIDP returns raw numeric
        # ``create_time`` / ``update_time`` fields.
        created_raw = result.get("create_time")
        updated_raw = result.get("update_time")
        if created_raw is not None and "created_at" not in result:
            result["created_at"] = _timestamp_to_iso(created_raw)
        if updated_raw is not None and "updated_at" not in result:
            result["updated_at"] = _timestamp_to_iso(updated_raw)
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

        upstream_reason = _extract_upstream_error(e.response)
        if upstream_reason is None:
            # Upload keeps AIDP's bilingual `detail.reason_zh/reason_en`
            # contract instead of the generic `error` envelope.
            try:
                upload_error = e.response.json()
            except (TypeError, ValueError):
                upload_error = None
            if isinstance(upload_error, dict):
                upstream_reason = _normalize_upstream_error(
                    upload_error.get("detail")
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

# Channel entries are read through alias lists because AIDP deployments spell
# these fields differently. Only the forms actually observed are listed; adding
# a new spelling here is enough to support another deployment.
_CHANNEL_FS_ID_KEYS = (
    "fs_id",
    "fsId",
    "fsid",
    "file_system_id",
    "fileSystemId",
    "file_sys_id",
    "filesystem_id",
)
_CHANNEL_SRC_DIR_KEYS = (
    "src_dir",
    "srcDir",
    "source_dir",
    "sourceDir",
    "source_path",
    "sourcePath",
    "dir_path",
    "dirPath",
    "input_dir",
    "inputDir",
)
_CHANNEL_KB_ID_KEYS = (
    "kds_id",
    "kdsId",
    "knowledge_base_id",
    "knowledgeBaseId",
    "kb_id",
    "kbId",
    "knowledge_base_ids",
    "knowledgeBaseIds",
)


def _first_non_empty_string(item: Dict[str, Any], keys: tuple) -> str | None:
    """Return the first non-empty string among ``keys``, or ``None``."""
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _lookup_channel_field(item: Dict[str, Any], keys: tuple) -> str | None:
    """Return the first non-empty string among ``keys``, nested dicts included.

    Deployments nest the addressing fields differently (for example under a
    ``config`` or ``file_system`` object next to the channel's own keys), so one
    level of nested dictionaries is inspected before giving up. Without this a
    channel holding both values could look unusable purely because of nesting,
    which silently drops the whole status feature back to the ingested-files
    listing.
    """
    found = _first_non_empty_string(item, keys)
    if found is not None:
        return found
    for value in item.values():
        if isinstance(value, dict):
            found = _first_non_empty_string(value, keys)
            if found is not None:
                return found
    return None


def _references_kb_id(value: Any, kds_id: str) -> bool:
    """Return whether a channel field references ``kds_id``.

    Accepts a scalar id, a list of ids, or a directory string such as
    ``/knowledge/<kds_id>`` — a channel is bound to a knowledge base either by
    an explicit id field or by pointing its source directory at that KB.
    """
    if isinstance(value, str):
        return value == kds_id or kds_id in value.split("/")
    if isinstance(value, (list, tuple, set)):
        return any(_references_kb_id(entry, kds_id) for entry in value)
    return False


def _channel_references_kb_id(item: Dict[str, Any], kds_id: str) -> bool:
    """Return whether any channel field (nested ones included) references the KB.

    Fields are matched by name first, then every remaining scalar/list value is
    checked so a build that binds a channel to its knowledge base through an
    undocumented field (a pipeline name, a path) still resolves.
    """
    for key, value in item.items():
        if key in _CHANNEL_KB_ID_KEYS and _references_kb_id(value, kds_id):
            return True
        if isinstance(value, dict) and _channel_references_kb_id(value, kds_id):
            return True
        if isinstance(value, (str, list, tuple, set)) and _references_kb_id(
            value, kds_id
        ):
            return True
    return False


def select_aidp_channel(
    channels: List[Dict[str, Any]],
    kds_id: str | None = None,
) -> Dict[str, str] | None:
    """Pick the ingestion channel whose files feed ``kds_id``.

    Selection order:
      1. a channel that references ``kds_id`` (id field or source directory),
      2. otherwise the first channel carrying both ``fs_id`` and a source dir.

    Step 2 covers deployments that keep a single channel per tenant, where the
    history lookup is intentionally directory-wide. Returns ``None`` when no
    channel carries the pair the history API needs, so the caller can fall back
    to the completed-files listing.
    """
    usable: List[Dict[str, str]] = []
    for channel in channels:
        if not isinstance(channel, dict):
            continue
        fs_id = _lookup_channel_field(channel, _CHANNEL_FS_ID_KEYS)
        src_dir = _lookup_channel_field(channel, _CHANNEL_SRC_DIR_KEYS)
        if not fs_id or not src_dir:
            continue
        usable.append({"fs_id": fs_id, "src_dir": src_dir})
        if kds_id and _channel_references_kb_id(channel, kds_id):
            return usable[-1]

    return usable[0] if usable else None


def list_aidp_channels_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    tenant_id: str | None = None,
) -> Dict[str, Any]:
    """List the ingestion pipelines feeding one knowledge base via AIDP API.

    Endpoint: ``GET /KnowledgeBase/Tenants/{tenant}/KnowledgeBases/{kds_id}/Channels``
    Response: ``{"value": [{"fs_id": ..., "src_dir": ...}, ...]}``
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
        items = _extract_list_payload(result)
        if items is None:
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "Unexpected AIDP channel list response format",
            )
        # Downstream readers always read ``value``, so the extracted items are
        # re-emitted under that canonical key whichever envelope this build used.
        payload = result if isinstance(result, dict) else {}
        payload["value"] = [item for item in items if isinstance(item, dict)]
        return payload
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
        items = _extract_list_payload(result)
        if items is None:
            raise AppException(
                ErrorCode.AIDP_RESPONSE_ERROR,
                "Unexpected AIDP file history response format",
            )
        normalized_items = [
            _normalize_history_doc(item) if isinstance(item, dict) else item
            for item in items
        ]
        _warn_when_history_status_unreadable(normalized_items, normalized_fs_id)
        payload = result if isinstance(result, dict) else {}
        payload["value"] = normalized_items
        return payload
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


def get_aidp_doc_archive_impl(
    server_url: str,
    api_key: str,
    kds_id: str,
    file_uuid: str,
) -> Dict[str, Any]:
    """Read the ingestion archive of one terminal AIDP knowledge file.

    Endpoint: ``GET .../KnowledgeBases/{kds_id}/KnowledgeFiles/{file_uuid}/Archive``
    Response: ``{"code": 200, "data": {...,"stage_durations":"...","stage_progresses":"...","total_duration":<seconds>}}``

    AIDP generates the archive once a file reaches a terminal status, so a
    missing archive or a non-zero business ``code`` is a normal transient
    answer for a file that just settled. The upstream code/message are kept in
    the diagnostic details while the message returned to the UI stays readable.
    """
    normalized_url = _validate_params(server_url, api_key)

    if not isinstance(kds_id, str) or not kds_id.strip():
        raise AppException(
            ErrorCode.AIDP_CONFIG_INVALID,
            "AIDP file archive requires a non-empty knowledge base id",
        )
    normalized_uuid = file_uuid.strip() if isinstance(file_uuid, str) else ""
    if not normalized_uuid:
        raise AppException(
            ErrorCode.AIDP_CONFIG_INVALID,
            "AIDP file archive requires a non-empty file UUID",
        )

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }
    archive_path = _get_file_archive_path(kds_id.strip(), normalized_uuid)
    archive_url = urljoin(f"{normalized_url}/", archive_path)
    logger.info(
        "Reading AIDP file archive %s of KB %s from %s",
        normalized_uuid,
        kds_id,
        archive_url,
    )

    try:
        client = http_client_manager.get_sync_client(
            base_url=normalized_url,
            timeout=_AIDP_READ_TIMEOUT_SECONDS,
            verify_ssl=False,
        )
        response = _request_with_retry(
            lambda: client.get(archive_url, headers=headers),
            context=f"doc-archive:{kds_id}",
        )
        response.raise_for_status()
        result = response.json()
    except httpx.RequestError as e:
        logger.exception("AIDP file archive request failed: %s", e)
        raise AppException(
            ErrorCode.AIDP_CONNECTION_ERROR,
            f"AIDP API request failed: {str(e)}",
        )
    except httpx.HTTPStatusError as e:
        _raise_aidp_http_error(e, "file archive")
    except ValueError as e:
        logger.exception("Failed to parse AIDP file archive response: %s", e)
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            f"Failed to parse AIDP API response: {str(e)}",
        )

    if not isinstance(result, dict):
        raise AppException(
            ErrorCode.AIDP_RESPONSE_ERROR,
            "Unexpected AIDP file archive response format",
        )
    code = result.get("code")
    data = result.get("data")
    if code not in (None, 0, 200, "0", "200") or not isinstance(data, dict):
        upstream_message = (
            result.get("message") or result.get("msg") or result.get("detail")
        )
        logger.warning(
            "AIDP file archive %s/%s unavailable: code=%r message=%r",
            kds_id,
            normalized_uuid,
            code,
            upstream_message,
        )
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            _normalize_upstream_error(upstream_message)
            or "AIDP file archive is not available",
            details={
                "upstream_code": code,
                "upstream_status": response.status_code,
            },
        )
    return _normalize_archive_payload(
        data, kds_id=kds_id, file_uuid=normalized_uuid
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
