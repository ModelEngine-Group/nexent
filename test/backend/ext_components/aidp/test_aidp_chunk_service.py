# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Coverage for the AIDP chunk service layer."""

from __future__ import annotations

import copy
import importlib
from unittest.mock import MagicMock

import httpx
import pytest


@pytest.fixture
def chunk(monkeypatch):
    module = importlib.import_module(
        "ext_components.aidp.services.aidp_chunk_service"
    )
    calls: list[tuple] = []
    payloads = {
        "value": [{"chunk_id": "11", "chunk_text": "a"}],
        "chunk_id": "11",
        "data": {"task_id": "t1"},
        "message": "queued",
    }

    def request(*args, **kwargs):
        calls.append((args, kwargs))
        return copy.deepcopy(payloads)

    monkeypatch.setattr(module, "_request_aidp_json", request)
    monkeypatch.setattr(module, "_get_chunks_path", lambda kds: f"/kb/{kds}/Chunks")
    monkeypatch.setattr(module, "_get_batch_metadata_path", lambda kds, **kw: f"/kb/{kds}/Batch")
    return module, calls


def test_pdf_structure_preserves_zero_based_anchors(chunk, monkeypatch):
    module, _ = chunk
    response = {"page_available": True, "nodes": [{"node_id": "n1", "page_index": 0}]}
    request = MagicMock(return_value=response)
    monkeypatch.setattr(module, "_request_aidp_json", request)
    monkeypatch.setattr(module.aidp_client, "_get_list_path", lambda: "/kb")
    assert module.get_file_structure_impl("s", "k", "7", "u") == response
    request.assert_called_once_with(
        "s", "k", "GET", "/kb/7/KnowledgeFiles/u/Structure", context="file-structure"
    )


@pytest.mark.parametrize("hit", [None, {"chunk_id": "11", "offset": 0, "page_ids": [0, 1]}])
def test_locate_preserves_miss_and_file_offset(chunk, monkeypatch, hit):
    module, _ = chunk
    request = MagicMock(return_value={"value": hit})
    monkeypatch.setattr(module, "_request_aidp_json", request)
    result = module.locate_aidp_chunk_impl("s", "k", "7", "u", 1)
    assert result == {"value": None if hit is None else {**hit, "chunk_id": 11}}
    request.assert_called_once_with(
        "s", "k", "POST", "/kb/7/Chunks/Locate",
        context="locate-chunk", json_body={"file_uuid": "u", "page_id": 1},
    )


def test_chunk_crud_and_metadata(chunk):
    module, calls = chunk
    assert module.list_aidp_chunks_impl("s", "k", "kb", "u")["value"][0]["chunk_id"] == 11
    assert module.get_aidp_chunk_impl("s", "k", "kb", 1)["chunk_id"] == 11
    assert module.create_aidp_chunk_impl("s", "k", "kb", "u", "text")["chunk_id"] == 11
    assert module.update_aidp_chunk_impl("s", "k", "kb", 1, "text")["chunk_id"] == 11
    module.remove_aidp_chunks_impl("s", "k", "kb", [1, 2])
    module.update_chunk_metadata_impl(
        "s",
        "k",
        "kb",
        od_id=1,
        metadata_json={"f": "v"},
        tag=["t"],
        chunk_id_list=[1],
        file_uuid_list=["u"],
    )
    assert len(calls) == 6


def test_chunk_image_returns_bytes(chunk, monkeypatch):
    module, _ = chunk
    client = MagicMock()
    client.get.return_value = httpx.Response(
        200,
        content=b"png",
        request=httpx.Request("GET", "http://aidp.example/x"),
    )
    monkeypatch.setattr(module.aidp_client.http_client_manager, "get_sync_client", MagicMock(return_value=client))
    monkeypatch.setattr(module, "_validate_params", lambda *a: "http://aidp.example")
    monkeypatch.setattr(module, "_get_view_image_path", lambda *a, **kw: "/image")
    monkeypatch.setattr(module, "_aidp_headers", lambda *a, **kw: {})
    assert module.get_aidp_image_impl("s", "k", "kb", "file") == b"png"


def test_chunk_id_normalization(chunk):
    module, _ = chunk
    assert module._normalize_chunk_id(True) is True
    assert module._normalize_chunk_id("12") == 12
    assert module._normalize_chunk_id("x") == "x"


def test_chunk_image_error_path(chunk, monkeypatch):
    module, _ = chunk
    client = MagicMock()
    client.get.side_effect = httpx.ConnectError("down")
    monkeypatch.setattr(module.aidp_client.http_client_manager, "get_sync_client", MagicMock(return_value=client))
    monkeypatch.setattr(module, "_validate_params", lambda *a: "http://aidp.example")
    monkeypatch.setattr(module, "_get_view_image_path", lambda *a, **kw: "/image")
    monkeypatch.setattr(module, "_aidp_headers", lambda *a, **kw: {})
    with pytest.raises(module.AppException):
        module.get_aidp_image_impl("s", "k", "kb", "file")
