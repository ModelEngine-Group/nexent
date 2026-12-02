# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import socket
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from management.api.knowledge_base.idata import router
from nexent.utils.http_client_manager import http_client_manager


@pytest.fixture
def idata_mock_url(monkeypatch):
    mock_dir = Path(__file__).resolve().parents[2] / "infra/mock-services/ext-knowledge-mock"
    monkeypatch.syspath_prepend(str(mock_dir))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    from idata_mock import create_router
    from mock_common import StateStore

    with TemporaryDirectory(prefix="idata-mock-") as state_dir, socket.socket() as listener:
        app = FastAPI()
        app.include_router(create_router(StateStore("idata", Path(state_dir))))
        listener.bind(("127.0.0.1", 0))
        base_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not worker.is_alive() or time.monotonic() >= deadline:
                    pytest.fail("The iData HTTP mock did not start")
                time.sleep(0.02)
            yield base_url
        finally:
            http_client_manager.close_client(base_url, timeout=10.0, verify_ssl=False)
            server.should_exit = True
            worker.join(timeout=10)
            assert not worker.is_alive(), "iData HTTP mock did not shut down"


@pytest.mark.case_id("IDATA-KB-METADATA-D2-001")
@pytest.mark.stage("D2")
def test_dataset_metadata_from_http_provider(idata_mock_url):
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        response = client.get("/idata/datasets", params={
            "idata_api_base": idata_mock_url,
            "api_key": "mock-idata-key",
            "user_id": "2052",
            "knowledge_space_id": "space-beta",
        })

    assert response.status_code == 200
    result = response.json()
    expected = [
        ("idata-kb-beta-1", "民航规章库", 12, 1746447891951),
        ("idata-kb-beta-empty", "test1", 0, 1746534291951),
    ]
    assert result["indices"] == [kb_id for kb_id, *_ in expected]
    assert result["count"] == len(result["indices_info"]) == len(expected)
    for entry, (kb_id, name, count, timestamp) in zip(result["indices_info"], expected):
        assert entry["name"] == kb_id
        assert entry["display_name"] == name
        metadata = entry["stats"]["base_info"]
        assert type(metadata["doc_count"]) is int
        assert metadata["doc_count"] == count
        assert type(metadata["creation_date"]) is int
        assert metadata["creation_date"] == timestamp
