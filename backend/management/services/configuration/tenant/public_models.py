# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Serialize display-only model configuration without returning credentials."""


def build_public_model_config(model_config: dict, model_name: str = "") -> dict:
    config = {
        "id": model_config.get("model_id"),
        "name": model_name,
        "displayName": model_config.get("display_name", ""),
        "apiConfig": {
            "apiKey": "",
            "hasApiKey": bool(model_config.get("api_key")),
            "modelUrl": model_config.get("base_url", ""),
        },
    }
    model_type = model_config.get("model_type", "")
    if "embedding" in model_type:
        config["dimension"] = model_config.get("max_tokens", 0)
    if model_type in {"stt", "tts"}:
        config.update({
            "modelFactory": model_config.get("model_factory", ""),
            "modelAppid": model_config.get("model_appid", ""),
            "accessToken": "",
            "hasAccessToken": bool(model_config.get("access_token")),
        })
    return config
