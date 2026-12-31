# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
from pathlib import Path

from jieba import analyse

logger = logging.getLogger("nlp.stopwords")


def load_stopwords(stopwords_name: str = "baidu_stopwords.txt", backup_url: str | None = None) -> None:
    """Load packaged stopwords or an absolute local path. The legacy backup_url is ignored."""
    path = Path(__file__).parent / stopwords_name
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        words = {line.strip() for line in lines if line.strip()}
        if not words or any(len(word) > 100 or "\x00" in word for word in words):
            raise ValueError("empty or malformed stopword list")
    except (OSError, ValueError) as exc:
        logger.warning("Cannot load stopwords from %s (%s), keeping existing dictionaries", path, exc)
        return

    # Apply the same validated snapshot to both extractors without reopening the file.
    analyse.default_tfidf.stop_words.update(words)
    analyse.default_textrank.stop_words.update(words)
