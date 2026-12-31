# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import runpy
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest


SDK = Path(__file__).resolve().parents[4] / "sdk"
NLP = SDK / "nexent/core/nlp"


@pytest.fixture
def loader(monkeypatch, mocker):
    # Isolate Jieba's process-wide dictionaries and catch downloads even when errors are swallowed.
    tfidf = {"existing"}
    textrank = {"existing"}
    analyse = SimpleNamespace(
        default_tfidf=SimpleNamespace(stop_words=tfidf),
        default_textrank=SimpleNamespace(stop_words=textrank),
    )
    get = mocker.Mock(side_effect=OSError("offline"))
    monkeypatch.setitem(sys.modules, "requests", SimpleNamespace(get=get))
    monkeypatch.setitem(sys.modules, "jieba", SimpleNamespace(analyse=analyse))
    load = runpy.run_path(str(NLP / "stopwords.py"))["load_stopwords"]
    yield load, tfidf, textrank
    get.assert_not_called()


def test_sdk_packages_baidu_stopwords():
    metadata = tomllib.loads((SDK / "pyproject.toml").read_text(encoding="utf-8"))
    resources = metadata["tool"]["setuptools"]["package-data"]["nexent.core.nlp"]
    assert "baidu_stopwords.txt" in resources
    assert (NLP / "baidu_stopwords.txt").is_file()


def test_default_list_loads_offline_from_any_working_directory(loader, tmp_path, monkeypatch):
    load, tfidf, textrank = loader
    monkeypatch.chdir(tmp_path)
    load()
    assert {"existing", "因为", "我们", "所以"} <= tfidf
    assert textrank == tfidf


def test_custom_file_is_read_only_and_legacy_url_is_ignored(loader, tmp_path):
    load, tfidf, textrank = loader
    path = tmp_path / "words.txt"
    content = "测试词\n\n" + "x" * 100
    path.write_text(content, encoding="utf-8")
    load(stopwords_name=str(path), backup_url="https://example.invalid/words")
    assert tfidf == textrank == {"existing", "测试词", "x" * 100}
    assert path.read_text(encoding="utf-8") == content


@pytest.mark.parametrize("data", [None, b"", b"  \n", b"valid\n\xff", b"bad\x00data", b"valid\n" + b"x" * 101])
def test_bad_list_warns_without_partial_updates_or_deletion(loader, tmp_path, caplog, data):
    load, tfidf, textrank = loader
    path = tmp_path / "words.txt"
    if data is not None:
        path.write_bytes(data)
    load(str(path))
    assert tfidf == textrank == {"existing"}
    assert any(record.levelname == "WARNING" and str(path) in record.message for record in caplog.records)
    assert (path.read_bytes() if path.exists() else None) == data


def test_unreadable_list_warns_and_keeps_defaults(loader, tmp_path, caplog):
    load, tfidf, textrank = loader
    load(str(tmp_path))
    assert tfidf == textrank == {"existing"}
    assert str(tmp_path) in caplog.text
