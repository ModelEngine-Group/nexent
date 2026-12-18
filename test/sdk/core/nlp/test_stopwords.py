# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest


# Import the loader without running the NLP package's startup download.
_source = Path(__file__).resolve().parents[4] / "sdk/nexent/core/nlp/stopwords.py"
_spec = spec_from_file_location("stopwords", _source)
stopwords = module_from_spec(_spec)
_spec.loader.exec_module(stopwords)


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
