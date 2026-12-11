# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Render prior user messages with their saved attachment references."""

import json


def turn_user_text(content):
    text = str(content["user_message"])
    attachments = content.get("attachments") or []
    if isinstance(attachments, str):
        try:
            attachments = json.loads(attachments)
        except (ValueError, TypeError):
            attachments = []
    if isinstance(attachments, list):
        references = [{key: item[key] for key in ("name", "url", "s3_url", "object_name", "type") if key in item}
                      for item in attachments if isinstance(item, dict)]
        if references:
            text += "\n<historical_attachments read_only=\"true\">\n" + json.dumps(
                references, ensure_ascii=False,
            ) + "\n</historical_attachments>"
    return text
