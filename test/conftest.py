# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Global test configuration for third-party component environment variables.

This file sets up environment variables for external services used in tests.
"""
import os
import re
import sys
import shutil
import tempfile
import types
import importlib.machinery
from pathlib import Path
from unittest.mock import MagicMock, Mock, call
from unittest.mock import patch as _patch

import pytest

def _migration_sql(path):
    """Read the original SQL section from the v2.10 release bundle."""
    text = path.with_name("v2.10.0_merged_migrations.sql").read_text(encoding="utf-8")
    marker = f"-- Source migration: {path.name}\n"
    section = text.split(marker, 1)[1].split("-- Source migration: ", 1)[0]
    return section.split("\n", 1)[1]


# Unit tests opt into the infrastructure-backed data plane only when they own its dependencies.
os.environ.setdefault('OPS_MONITORING_ENABLED', 'false')
os.environ.setdefault('LOCAL_FILE_MONITORING_ENABLED', 'false')
os.environ.setdefault('TRAJECTORY_READ_ENABLED', 'false')

# Optional SDK stubs (xlrd, supabase, etc.) live below; see the per-section
# comments.  The legacy mem0 stub block has been removed because the SDK
# no longer imports mem0 at module load time.

_optional_sdk_stubs: dict = {}

# Add backend and sdk directories to sys.path so that modules can be imported
# as `from backend.xxx import ...` and `from sdk.xxx import ...`
_test_root = os.path.dirname(os.path.abspath(__file__))
_repo_dir = os.path.dirname(_test_root)
_backend_dir = os.path.abspath(os.path.join(_test_root, "..", "backend"))
_sdk_dir = os.path.abspath(os.path.join(_test_root, "..", "sdk"))

if _repo_dir not in sys.path:
    sys.path.insert(0, _repo_dir)
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)
if _sdk_dir not in sys.path:
    sys.path.insert(0, _sdk_dir)

# A shared dev venv may resolve `nexent` through an editable install that
# points at another checkout (for example the deploy worktree's older SDK),
# which shadows this checkout's sdk directory. Drop those finders so imports
# resolve against the sources under test.
for _finder in list(sys.meta_path):
    _finder_module = getattr(type(_finder), "__module__", "") or ""
    _finder_name = getattr(type(_finder), "__name__", "") or ""
    if "__editable__" in _finder_module or "__editable__" in _finder_name:
        sys.meta_path.remove(_finder)
del _finder

_project_package_paths = {
    "agents": os.path.join(_backend_dir, "agents"),
    "consts": os.path.join(_backend_dir, "consts"),
    "utils": os.path.join(_backend_dir, "utils"),
    "nexent": os.path.join(_sdk_dir, "nexent"),
    "backend": _backend_dir,
    "backend.tools": os.path.join(_backend_dir, "tools"),
    "backend.mcp": os.path.join(_backend_dir, "mcp"),
}
for _namespace in ("management", "infrastructure", "web", "runtime", "contracts", "data_process", "gateway", "permission"):
    _namespace_path = Path(_repo_dir if _namespace in {"infrastructure", "web"} else _backend_dir) / _namespace
    _project_package_paths[_namespace] = str(_namespace_path)
    for _initializer in _namespace_path.rglob("__init__.py"):
        _relative = _initializer.parent.relative_to(_namespace_path)
        _package_name = ".".join((_namespace, *_relative.parts))
        _project_package_paths[_package_name] = str(_initializer.parent)

_project_package_roots = frozenset(name.partition(".")[0] for name in _project_package_paths)

# Keep a direct reference: some test modules replace the ``nexent`` package in
# ``sys.modules`` during collection, which would hide ``nexent.authz``.
try:
    from nexent.authz import table as _authz_table
except Exception:  # pragma: no cover - import failures fall back to no fixture
    _authz_table = None


def _restore_project_package_metadata() -> None:
    """Keep package-level test doubles capable of resolving real submodules."""
    active_parents = set()
    for module_name in tuple(sys.modules):
        root, separator, _ = module_name.partition(".")
        if not separator or root not in _project_package_roots:
            continue
        parent_name = module_name.rpartition(".")[0]
        while parent_name:
            if parent_name in _project_package_paths:
                active_parents.add(parent_name)
            parent_name = parent_name.rpartition(".")[0]
    for package_name, package_path in _project_package_paths.items():
        package_module = sys.modules.get(package_name)
        if package_module is None:
            if package_name not in active_parents:
                continue
            package_module = types.ModuleType(package_name)
            sys.modules[package_name] = package_module

        package_module.__path__ = [package_path]
        package_module.__package__ = package_name
        package_module.__spec__ = importlib.machinery.ModuleSpec(
            package_name,
            loader=None,
            is_package=True,
        )
        package_module.__spec__.submodule_search_locations = [package_path]

    # Managed workers may import modules while pytest repairs package links.
    for module_name, module in sys.modules.copy().items():
        parent_name, separator, child_name = module_name.rpartition(".")
        if not separator or parent_name not in _project_package_paths:
            continue
        parent_module = sys.modules.get(parent_name)
        if parent_module is not None:
            setattr(parent_module, child_name, module)


def pytest_collectstart(collector):
    """Repair package metadata before pytest imports each test module."""
    _restore_project_package_metadata()


@pytest.fixture(autouse=True)
def _restore_project_packages():
    """Repair package links changed during collection before each test runs."""
    _restore_project_package_metadata()
    yield


_BUILTIN_PERMISSION_ROW = re.compile(
    r"\('([A-Z_]+)',\s*'RESOURCE',\s*'([^']*)',\s*'([^']*)',\s*'([^']*)'\)"
)


def _builtin_permission_records():
    """Read the same built-in grants that a migrated database provides."""
    migrations = Path(__file__).resolve().parents[1] / "deploy/sql/migrations"
    records = [
        {
            "user_role": role,
            "permission_category": "RESOURCE",
            "permission_type": category,
            "permission_subtype": action,
            "tenant_id": tenant_id,
        }
        for role, category, action, tenant_id in _BUILTIN_PERMISSION_ROW.findall(
            _migration_sql(migrations / "v2.9.2_005_custom_roles.sql")
        )
    ]
    # 006 backfills mem.tenant:full_scope through a SELECT/VALUES form that the
    # tuple regex above cannot see; parse its seed list separately.
    seed_text = _migration_sql(migrations / "v2.9.2_006_memory_full_scope_seed.sql")
    values_clause = seed_text.split("FROM (VALUES", 1)[-1].split(") AS seed", 1)[0]
    for role in re.findall(r"'([A-Z_]+)'", values_clause):
        records.append({
            "user_role": role,
            "permission_category": "RESOURCE",
            "permission_type": "mem.tenant",
            "permission_subtype": "full_scope",
            "tenant_id": "",
        })
    return records


@pytest.fixture(autouse=True)
def _builtin_permission_snapshot():
    """Publish the built-in permission snapshot without a database connection."""
    if _authz_table is None:
        yield
        return
    records = _builtin_permission_records()
    if records:
        _authz_table.configure(lambda: records)
        _authz_table.refresh()
    try:
        yield
    finally:
        _authz_table.reset()

# Some test modules replace the ``consts`` package in ``sys.modules`` with a
# lightweight stub during collection.  Keep the agent-stream constant
# available as a fully-qualified module so later imports do not depend on the
# replacement parent still behaving like a package.
# The business constant module is lightweight and also owns workspace, stream,
# and official-skill defaults. Keep its complete real exports available.
from contracts.constants import constants as _agent_constants

# Stub xlrd — only required when tests exercise ``evaluation_set_excel_utils``
# in environments where the optional SDK is not installed.  We register a
# permissive module-like object that exposes ``open_workbook`` so the .xls
# parsing path can be imported without raising.  Individual test files
# (e.g. ``test_evaluation_set_excel_utils.py``) replace this with a richer
# fake that mimics the sheet-level API for the .xls tests.
class _XlrdProxy(types.ModuleType):
    """Permissive xlrd stub.

    Exposes a callable ``open_workbook`` attribute so that ``xlrd.open_workbook(...)``
    works at import time.  Returns a shape that satisfies the bits of the .xls
    parsing path used by ``evaluation_set_excel_utils`` well enough to import
    without crashing; richer behaviour is supplied by per-test-file overrides.
    """

    def __init__(self):
        super().__init__("xlrd")
        self._sentinel = object()

    def open_workbook(self, file_contents=b""):
        # Return a fully-formed stub book that survives ``sheet_by_index``,
        # ``sheet.nrows``, ``sheet.row_values`` and ``sheet.cell_value`` —
        # these are the four accessors used in the .xls branch.
        class _Sheet:
            nrows = 0
            def row_values(self, _rowx):
                return []

            def cell_value(self, _rowx, _colx):
                return None

        class _Book:
            def sheet_by_index(self, _idx):
                return _Sheet()

        return _Book()


if "xlrd" not in sys.modules or not hasattr(sys.modules["xlrd"], "open_workbook"):
    sys.modules["xlrd"] = _XlrdProxy()

# Pytest temp root lives OUTSIDE the repository tree.  A prior revision
# placed ``.pytest-tmp`` under ``test/../.pytest-tmp`` inside the workspace,
# which made GitHub Actions' post-job workspace cleanup trip over files
# that had landed with ``root`` ownership (tests spawning subprocesses or
# Docker containers).  The workspace-cleanup step fails with ``EACCES``
# and the whole job ends red even when every test passes.  Moving the root
# outside the workspace keeps the same isolation benefits while making the
# cleanup step invisible to post-job teardown.
# Explicit overrides (NEXENT_PYTEST_TMPDIR / PYTEST_TMP_ROOT /
# PYTEST_CACHE_ROOT) always win over the derived defaults.
_pytest_cache_root = os.environ.get(
    "PYTEST_CACHE_ROOT",
    os.path.abspath(os.path.join(_test_root, "..", ".pytest_cache")),
)
_explicit_tmp_root = os.environ.get(
    "NEXENT_PYTEST_TMPDIR"
) or os.environ.get("PYTEST_TMP_ROOT")
_explicit_cache_root = bool(os.environ.get("PYTEST_CACHE_ROOT"))
_tmp_root = _explicit_tmp_root or os.path.abspath(
    os.path.join(_test_root, "..", ".pytest-tmp")
)
# Prefer an out-of-workspace location.  CI always sets HOME/TMPDIR to
# writable paths outside the checkout tree; when none are available we
# fall back to the platform's default temp dir (``/tmp`` on Linux,
# ``$TEMP`` elsewhere) so the repo root never hosts temp files.
_home_tmp = os.environ.get("TMPDIR") or os.environ.get("TEMP") or os.environ.get("TMP") or os.environ.get("HOME")
if _home_tmp:
    if not _explicit_cache_root:
        _pytest_cache_root = os.path.join(_home_tmp, "pytest-cache")
    if not _explicit_tmp_root:
        _tmp_root = os.path.join(_home_tmp, "pytest-tmp")
# Last-resort platform default — never leave temp paths inside the repo.
if not _explicit_tmp_root and (not _home_tmp or os.path.commonpath(
    [str(_tmp_root), os.path.abspath(os.path.join(_test_root, ".."))]
) == os.path.abspath(os.path.join(_test_root, ".."))):
    _tmp_root = tempfile.gettempdir() + "/pytest-tmp"
    if not _explicit_cache_root:
        _pytest_cache_root = tempfile.gettempdir() + "/pytest-cache"
os.makedirs(_tmp_root, exist_ok=True)
os.makedirs(_pytest_cache_root, exist_ok=True)
os.environ.setdefault("TMP", _tmp_root)
os.environ.setdefault("TEMP", _tmp_root)
os.environ.setdefault("TMPDIR", _tmp_root)
tempfile.tempdir = _tmp_root

# MinIO Configuration
os.environ.setdefault('MINIO_ENDPOINT', 'http://localhost:9000')
os.environ.setdefault('MINIO_ACCESS_KEY', 'minioadmin')
os.environ.setdefault('MINIO_SECRET_KEY', 'minioadmin')
os.environ.setdefault('MINIO_REGION', 'us-east-1')
os.environ.setdefault('MINIO_DEFAULT_BUCKET', 'test-bucket')

# Elasticsearch Configuration
os.environ.setdefault('ELASTICSEARCH_HOST', 'http://localhost:9200')
os.environ.setdefault('ELASTICSEARCH_API_KEY', 'test-es-key')
os.environ.setdefault('ELASTIC_PASSWORD', 'test-password')

# PostgresSQL Configuration
os.environ.setdefault('POSTGRES_HOST', 'localhost')
os.environ.setdefault('POSTGRES_USER', 'test_user')
os.environ.setdefault('POSTGRES_PASSWORD', 'test_password')
os.environ.setdefault('POSTGRES_DB', 'test_db')
os.environ.setdefault('POSTGRES_PORT', '5432')


class _PatchProxy:
    def __init__(self, owner):
        self._owner = owner

    def __call__(self, target, *args, **kwargs):
        return self._owner._start(_patch(target, *args, **kwargs))

    def object(self, target, attribute, *args, **kwargs):
        return self._owner._start(_patch.object(target, attribute, *args, **kwargs))

    def dict(self, target, *args, **kwargs):
        return self._owner._start(_patch.dict(target, *args, **kwargs))


class _MiniMocker:
    Mock = Mock
    call = call

    def __init__(self):
        self._patchers = []
        self.patch = _PatchProxy(self)

    def _start(self, patcher):
        value = patcher.start()
        self._patchers.append(patcher)
        return value

    def stopall(self):
        while self._patchers:
            self._patchers.pop().stop()


@pytest.fixture
def mocker():
    helper = _MiniMocker()
    try:
        yield helper
    finally:
        helper.stopall()


@pytest.fixture
def prepared_evaluation_config_snapshot(monkeypatch):
    """Install the managed configuration snapshot read by prepared evaluation."""
    from contracts.system.settings_catalog import DEFAULT_CATALOG
    from runtime.agentos.prepared import evaluation as prepared_evaluation
    from test.backend.configuration.test_catalog import EXPECTED_DEFAULTS

    snapshot = DEFAULT_CATALOG.build_snapshot(EXPECTED_DEFAULTS)
    monkeypatch.setattr(prepared_evaluation, "get_config_snapshot", lambda: snapshot)
    return snapshot


@pytest.fixture
def tmp_path():
    """Use a repo-local temp dir instead of pytest's default temp root."""
    path = Path(tempfile.mkdtemp(prefix="tmp-", dir=_tmp_root))
    try:
        yield path
    finally:
        _robust_rmtree(path)


def _robust_rmtree(root: Path) -> None:
    """Best-effort recursive remove that survives permission oddities.

    Some tests create files via subprocesses or inside isolated runners
    whose effective user differs from the pytest runner (common on Linux
    CI where subprocesses land files owned by ``root`` inside a temp dir
    created by the ``runner`` user). A plain ``shutil.rmtree`` with
    ``ignore_errors=True`` silently leaves those files behind; GitHub
    Actions' post-job cleanup then fails with ``EACCES`` when it tries to
    remove the whole workspace.

    This helper walks the tree and for each entry without delete/write
    permissions on the current user, chmod's the file/directory to add
    owner write (and for directories, the write+exec bits needed to
    unlink children). It then falls back to ``shutil.rmtree``. Any file
    that still cannot be removed after the permission repair is logged
    but not propagated as a failure — the fixture already finished and
    we want test results, not cleanup flakiness.
    """
    if not root.exists():
        return
    import stat as _stat

    def _repair_perms(target):
        try:
            st = os.stat(target)
        except FileNotFoundError:
            return
        mode = st.st_mode
        # Always ensure owner write; add exec on directories so we can
        # descend into them to unlink children before removing the dir.
        new_mode = mode | _stat.S_IWUSR
        if _stat.S_ISDIR(mode):
            new_mode |= _stat.S_IXUSR
            # Best-effort group/world write too — CI containers sometimes
            # run as runner while tests spawn processes that land files
            # owned by a differing uid (root, nobody, ...). Adding group
            # write covers the common "same group, different user" case.
            new_mode |= _stat.S_IWGRP | _stat.S_IXGRP
        try:
            os.chmod(target, new_mode)
        except OSError:
            pass

    _repair_perms(root)
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        for d in dirnames:
            _repair_perms(os.path.join(dirpath, d))
        for f in filenames:
            _repair_perms(os.path.join(dirpath, f))
    try:
        shutil.rmtree(root)
    except (PermissionError, OSError):
        # Already repaired above; if something still blocks removal we log
        # to stderr and move on. The GitHub Actions runner will either
        # clean it later or report the leftovers as a non-blocking warning.
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                for name in filenames:
                    _repair_perms(os.path.join(dirpath, name))
                for name in dirnames:
                    _repair_perms(os.path.join(dirpath, name))
            shutil.rmtree(root)
        except Exception as exc:
            import sys
            print(f"[conftest] tmp_path cleanup best-effort failed: {exc}",
                  file=sys.stderr)


def install_supabase_mock():
    """Install a structured supabase package mock into ``sys.modules``.

    ``permission.authentication.session`` imports ``from supabase.lib.client_options
    import SyncClientOptions`` at module load time. Test files that simply
    replace ``sys.modules['supabase']`` with a bare ``MagicMock`` cause that
    import to fail (the mock has no ``.lib.client_options`` attribute),
    which in turn makes every test that transitively imports ``auth_utils``
    (for example anything that imports ``management.services.identity.users``) fail
    during collection.

    This helper installs a package-like mock that exposes the attributes
    used by the production code paths we exercise in unit tests, while
    still letting tests override individual functions via ``monkeypatch``
    or ``patch``.
    """
    supabase_mock = MagicMock()
    supabase_mock.create_client = MagicMock()

    supabase_lib_mock = types.ModuleType("supabase.lib")
    supabase_client_options_mock = types.ModuleType(
        "supabase.lib.client_options"
    )

    class _SyncClientOptions:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    supabase_client_options_mock.SyncClientOptions = _SyncClientOptions
    supabase_lib_mock.client_options = supabase_client_options_mock
    supabase_mock.lib = supabase_lib_mock

    sys.modules['supabase'] = supabase_mock
    sys.modules['supabase.lib'] = supabase_lib_mock
    sys.modules['supabase.lib.client_options'] = supabase_client_options_mock

    return supabase_mock


@pytest.fixture(autouse=True)
def _supabase_mock():
    """Re-install the supabase mock before each test.

    Module-level ``sys.modules['supabase']`` overrides in test files
    (e.g. ``sys.modules['supabase'] = MagicMock()``) strip out the
    structured attributes (``lib``, ``lib.client_options``,
    ``SyncClientOptions``) that ``permission.authentication.session`` resolves at
    import time. The module-level install below covers collection, but
    any test that re-mocks ``supabase`` after collection needs the
    structured attributes re-installed before its test body runs.
    """
    install_supabase_mock()
    yield


# Install a sane supabase mock at collection time so test modules that
# import ``permission.authentication.session`` (directly or transitively) succeed
# during pytest's collection phase, before any test fixture has had a
# chance to run. The ``_supabase_mock`` autouse fixture above re-runs the
# install before each test body in case individual test modules
# overwrote ``sys.modules['supabase']``.
if 'supabase' not in sys.modules:
    install_supabase_mock()
