# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest


@pytest.fixture
def package_metadata(pytestconfig, monkeypatch):
    conftest_path = Path(__file__).resolve().parents[1] / "conftest.py"
    conftest = pytestconfig.pluginmanager.get_plugin(str(conftest_path))
    modules = {}
    monkeypatch.setattr(conftest, "sys", SimpleNamespace(modules=modules))
    return conftest._restore_project_package_metadata, modules


def test_restores_missing_package_chain_and_keeps_unrelated_modules(package_metadata):
    restore, modules = package_metadata
    root = ModuleType("infrastructure")
    handler = ModuleType("infrastructure.web.server.handler")
    external = ModuleType("backend_external")
    modules.update(
        {
            "infrastructure": root,
            "infrastructure.web": None,
            "infrastructure.web.server.handler": handler,
            "backend.mcp": None,
            "backend_external": external,
            "backend_external.http.server": ModuleType("backend_external.http.server"),
        }
    )

    restore()

    web = modules["infrastructure.web"]
    server = modules["infrastructure.web.server"]
    assert root.web is web
    assert web.server is server
    assert server.handler is handler
    assert server.__package__ == "infrastructure.web.server"
    assert server.__spec__.submodule_search_locations == server.__path__
    assert Path(server.__path__[0]).parts[-3:] == ("infrastructure", "web", "server")
    assert modules["backend.mcp"] is None
    assert not hasattr(root, "mcp")
    assert "backend_external.http" not in modules
    assert not hasattr(external, "__path__")


def test_restores_changed_metadata_and_links_with_same_module_names(package_metadata):
    restore, modules = package_metadata
    parent_name = "backend"
    child_name = "backend.tools"
    parent = ModuleType(parent_name)
    child = ModuleType(child_name)
    modules.update({parent_name: parent, child_name: child})
    restore()

    replacement = ModuleType(child_name)
    modules[child_name] = replacement
    parent.__path__.clear()
    del parent.tools
    restore()

    assert parent.tools is replacement
    assert parent.__package__ == parent_name
    assert Path(parent.__path__[0]).name == parent_name
