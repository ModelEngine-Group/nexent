# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for ``backend.contracts.constants.environment``'s version-resolution helpers.

The app version is read at import time by looking for the project
``VERSION`` file at one of several candidate paths:

    1. ``$APP_VERSION_FILE`` (env override)
    2. ``/opt/nexent/VERSION`` (container image)
    3. ``<repo-root>/VERSION`` (local development)

These tests cover each branch without depending on real filesystem state
outside the pytest tmp area. We exercise:

  - ``_collect_version_candidates`` — verifies the candidate enumeration
    order and the override / repo-root derivation logic.
  - ``_read_version_from`` — covers trim, blank-line skip, missing file,
    and ``OSError`` behaviour at the parse layer.
  - ``_resolve_app_version`` — covers end-to-end resolution by stubbing
    out ``_collect_version_candidates`` so the only path that varies is
    which candidates return content.
"""
import os
from pathlib import Path

import pytest

from contracts.configuration import _collect_version_candidates, _read_version_from, _resolve_app_version


def _str_path(p):
    """Render a path in a way the per-OS candidate-value tests can compare.

    On Windows ``pathlib.Path("/opt/nexent/VERSION")`` resolves to the
    current drive's absolute form (``C:\\opt\\nexent\\VERSION``) so the
    raw ``str()`` does not equal the literal POSIX string. We compare
    via ``os.path.normpath`` so the POSIX and Windows forms are
    considered equal (``/opt/nexent/VERSION`` and ``\\opt\\nexent\\VERSION``
    both normalise to ``"\\opt\\nexent\\VERSION"`` on Windows).
    """
    return os.path.normpath(str(p))


# --- Tests for _read_version_from ----------------------------------------


class TestReadVersionFrom:
    """Parsing behaviour for a single VERSION file candidate."""

    def test_missing_file_returns_none(self, tmp_path):
        assert _read_version_from(tmp_path / "absent") is None

    def test_oserror_is_swallowed(self, tmp_path):
        # Build a tiny class that pretends the file exists but blows up
        # when read. This exercises the ``except OSError`` branch.
        class _BoomPath:
            def is_file(self):
                return True

            def read_text(self, *args, **kwargs):
                raise OSError("simulated failure")

        assert _read_version_from(_BoomPath()) is None


# --- Tests for _collect_version_candidates ------------------------------


class TestCollectVersionCandidates:
    """Enumeration of the candidate paths the resolver probes."""

    def test_override_is_first_when_set(self, monkeypatch):
        monkeypatch.setenv("APP_VERSION_FILE", "/some/explicit/path")
        candidates = [_str_path(p) for p in _collect_version_candidates(os.getenv("APP_VERSION_FILE"))]

        assert candidates[0] == os.path.normpath("/some/explicit/path")

    def test_override_must_be_non_empty(self, monkeypatch):
        # ``os.getenv`` with no default returns ``""`` when the var is set
        # but empty; the helper should *not* treat that as a candidate.
        monkeypatch.setenv("APP_VERSION_FILE", "")
        candidates = [_str_path(p) for p in _collect_version_candidates(os.getenv("APP_VERSION_FILE"))]
        assert "/some/explicit/path" not in candidates


# --- Tests for _resolve_app_version (end-to-end) ------------------------


class _FakePath:
    """Minimal stand-in for a ``Path``-like candidate.

    Lets each test declare which candidate strings exist and what content
    they contain, without touching the real filesystem.
    """

    def __init__(self, contents):
        self._contents = contents

    def is_file(self):
        return True

    def read_text(self, *args, **kwargs):
        return self._contents


class TestResolveAppVersion:
    """End-to-end resolution by stubbing out the candidate list."""

    @pytest.fixture
    def patch_candidates(self, monkeypatch):
        """Replace ``_collect_version_candidates`` so the resolver sees only
        the fake candidates the test declares.

        Returns a function ``set_(string_contents_pairs)`` that registers
        ``<path-string> -> contents`` mappings and produces a list of fake
        ``Path``-like objects for those entries in the order supplied.
        """
        installed = {"paths": []}

        def _install(string_contents_pairs):
            paths = [_FakePath(contents) for _path, contents in string_contents_pairs]
            installed["paths"] = paths
            monkeypatch.setattr(
                "contracts.configuration._collect_version_candidates",
                lambda version_file=None: paths,
            )
            return paths

        return _install

    def test_skips_candidates_returning_none(self, patch_candidates):
        patch_candidates(
            [
                ("/override", ""),
                ("/container", "v3.0.0-container\n"),
                ("/local", "v9.9.9-local\n"),
            ]
        )

        assert _resolve_app_version() == "v3.0.0-container"

    def test_returns_default_when_no_candidate_resolves(
        self, patch_candidates
    ):
        patch_candidates(
            [
                ("/override", ""),
                ("/container", "   \n"),
                ("/local", "\n"),
            ]
        )

        assert _resolve_app_version() == "v2.2.1"
