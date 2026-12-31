# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace

import pytest

from nexent.core.model_service.profiles import outlet_controls, resolver


@pytest.fixture
def load_catalog(mocker):
    mocker.patch.object(outlet_controls, "_shutdown_preferences", None)
    return mocker.patch.object(resolver, "load_profile_catalog")


def test_concurrent_first_use_loads_one_complete_preference_map(load_catalog):
    workers = 8
    start = Barrier(workers, timeout=5)
    duplicate_load = Event()

    def load():
        if load_catalog.call_count > 1:
            duplicate_load.set()
        # Keep the first miss open while the other callers enter the cache.
        duplicate_load.wait(0.25)
        return SimpleNamespace(models={
            key: SimpleNamespace(capabilities={"reasoning": {"can_disable": value}})
            for key, value in (("allowed", True), ("locked", False), ("unknown", None))
        })

    def read():
        start.wait()
        return outlet_controls._model_shutdown_preferences()

    load_catalog.side_effect = load
    with ThreadPoolExecutor(max_workers=workers) as executor:
        pending = [executor.submit(read) for _ in range(workers)]
        results = [future.result(timeout=5) for future in pending]

    load_catalog.assert_called_once_with()
    assert results[0] == {"allowed": True, "locked": False}
    assert all(result is results[0] for result in results)
    assert outlet_controls._model_shutdown_preferences() is results[0]
    assert load_catalog.call_count == 1


def test_failed_initialization_retries_and_caches_an_empty_catalog(load_catalog):
    load_catalog.side_effect = [ValueError("invalid catalog"), SimpleNamespace(models={})]
    with pytest.raises(ValueError, match="invalid catalog"):
        outlet_controls._model_shutdown_preferences()
    assert outlet_controls._model_shutdown_preferences() == {}
    assert outlet_controls._model_shutdown_preferences() == {}
    assert load_catalog.call_count == 2
