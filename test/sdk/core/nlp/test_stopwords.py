# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace

import pytest


# Import the loader without running the NLP package's startup download.
_source = Path(__file__).resolve().parents[4] / "sdk/nexent/core/nlp/stopwords.py"
_spec = spec_from_file_location("stopwords", _source)
stopwords = module_from_spec(_spec)
_spec.loader.exec_module(stopwords)


def test_overlapping_download_cannot_remove_validated_stopwords(monkeypatch, tmp_path):
    monkeypatch.setattr(stopwords.tempfile, "tempdir", str(tmp_path))
    downloads = iter(["isolated-word\n", ""])
    monkeypatch.setattr(stopwords.requests, "get", lambda *a, **kw: SimpleNamespace(text=next(downloads)))
    tfidf = stopwords.analyse.default_tfidf
    monkeypatch.setattr(tfidf, "stop_words", set())

    def apply_after_invalid_download(path):
        # Another worker rejects its download between validation and jieba opening the file.
        stopwords.load_stopwords()
        tfidf.set_stop_words(path)

    monkeypatch.setattr(stopwords.analyse, "set_stop_words", apply_after_invalid_download)
    stopwords.load_stopwords()

    assert tfidf.stop_words == {"isolated-word"}
    assert not list(tmp_path.iterdir())


def test_unavailable_temporary_directory_skips_download(mocker):
    mocker.patch.object(stopwords.tempfile, "TemporaryDirectory", side_effect=OSError("unavailable"))
    download = mocker.patch.object(stopwords, "download_stopwords")

    stopwords.load_stopwords()

    download.assert_not_called()


def test_valid_download_is_applied(mocker, tmp_path):
    mocker.patch.object(stopwords.requests, "get").return_value.text = "the\nand\n"
    apply = mocker.patch.object(stopwords.analyse, "set_stop_words")
    path = tmp_path / "words.txt"

    stopwords.load_stopwords(str(path))

    apply.assert_called_once_with(str(path))
    assert path.read_text(encoding="utf-8") == "the\nand\n"


@pytest.mark.parametrize("content", ["", "x" * 101])
def test_invalid_download_is_removed_without_applying_it(mocker, tmp_path, content):
    mocker.patch.object(stopwords.requests, "get").return_value.text = content
    apply = mocker.patch.object(stopwords.analyse, "set_stop_words")
    path = tmp_path / "words.txt"

    stopwords.load_stopwords(str(path))

    apply.assert_not_called()
    assert not path.exists()


def test_download_failure_preserves_existing_dictionary(mocker, tmp_path):
    mocker.patch.object(stopwords.requests, "get", side_effect=ConnectionError("offline"))
    apply = mocker.patch.object(stopwords.analyse, "set_stop_words")

    stopwords.load_stopwords(str(tmp_path / "words.txt"))

    apply.assert_not_called()


def test_file_removed_after_download_preserves_existing_dictionary(mocker, tmp_path):
    mocker.patch.object(stopwords, "download_stopwords", return_value=True)
    apply = mocker.patch.object(stopwords.analyse, "set_stop_words")

    stopwords.load_stopwords(str(tmp_path / "words.txt"))

    apply.assert_not_called()
