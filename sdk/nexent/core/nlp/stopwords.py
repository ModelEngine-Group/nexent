# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
import os
import tempfile

import requests
from jieba import analyse

logger = logging.getLogger("nlp.stopwords")


def download_stopwords(url: str, save_path: str) -> bool:
    """Download stopwords file"""
    try:
        logger.info(f"Downloading stopwords: {url}")
        response = requests.get(url, timeout=10)
        response.encoding = 'utf-8'
        with open(save_path, 'w', encoding='utf-8') as f:
            f.write(response.text)
        logger.info(f"Stopwords saved to: {os.path.abspath(save_path)}")
        return True
    except Exception as e:
        logger.info(f"Failed to download stopwords: {str(e)}")
        return False


def load_stopwords(stopwords_name='baidu_stopwords.txt',
                   backup_url='https://raw.githubusercontent.com/goto456/stopwords/master/baidu_stopwords.txt'):
    """
    Load stopwords (automatically download to temporary file)

    Args:
        stopwords_name: Temporary filename or caller-owned absolute path
        backup_url: Backup download url
    """
    if os.path.isabs(stopwords_name):
        return _load_stopwords_file(stopwords_name, backup_url)

    # Keep each download private until both jieba analyzers have read it.
    try:
        with tempfile.TemporaryDirectory(prefix="nexent-stopwords-") as directory:
            _load_stopwords_file(os.path.join(directory, stopwords_name), backup_url)
    except OSError as exc:
        logger.warning("Stopwords temporary directory unavailable: %s", exc)


def _load_stopwords_file(stopwords_path, backup_url):
    if not download_stopwords(backup_url, stopwords_path):
        logger.error(f"Unable to download stopwords from: {backup_url}")
        return

    # Stopwords are optional for term weighting.
    try:
        with open(stopwords_path, 'r', encoding='utf-8') as f:
            first_line = f.readline().strip()
        if not first_line or len(first_line) > 100:  # Simple format validation
            os.remove(stopwords_path)  # Delete potentially corrupted file
            logger.error("Stopwords file format is invalid, file has been deleted, please try again")
            return

        # Configure to jieba
        analyse.set_stop_words(stopwords_path)
    except OSError as exc:
        logger.warning("Failed to apply stopwords (%s); continuing without them", exc)
