# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from test.backend.management.import_patching import patch_import_object_context
import sys
from pathlib import Path

import pytest
from unittest.mock import AsyncMock, MagicMock

TEST_ROOT = Path(__file__).resolve().parents[2]
if str(TEST_ROOT) not in sys.path:
    sys.path.append(str(TEST_ROOT))

import management.services.file.image_content  # noqa: F401 - Load the capability before legacy SDK stubs.

from test.common.test_mocks import bootstrap_test_env

helpers_env = bootstrap_test_env()

helpers_env["mock_const"].DATA_PROCESS_SERVICE = "http://mock-data-process-service"
helpers_env["mock_const"].MODEL_CONFIG_MAPPING = {
    "vlm": "vlm_model_config",
    "vlm3": "video_model_config",
}
mock_const = helpers_env["mock_const"]


from management.services.file.image_proxy import get_image_understanding_model, get_video_understanding_model, get_vlm_model, proxy_image_impl
from management.services.file import image_proxy as image_service_module

if "services" in sys.modules:
    setattr(sys.modules["services"], "image_service", image_service_module)

# Sample test data
test_url = "https://example.com/image.jpg"
success_response = {
    "success": True,
    "data": "base64_encoded_image_data",
    "mime_type": "image/jpeg"
}
error_response = {
    "success": False,
    "error": "Failed to fetch image or image format not supported"
}


@patch_import_object_context(image_service_module, 'OpenAIVLModel')
@patch_import_object_context(image_service_module, 'MessageObserver')
@patch_import_object_context(image_service_module, 'get_model_name_from_config')
@patch_import_object_context(image_service_module, 'tenant_config_manager')
def test_get_vlm_model_success(mock_tenant_config_manager, mock_get_model_name, mock_message_observer, mock_openai_vl_model):
    """Ensure get_vlm_model builds OpenAIVLModel with tenant config."""
    mock_config = {
        "base_url": "https://mock-api",
        "api_key": "secret",
        "model_name": "gpt-4v"
    }
    mock_tenant_config_manager.get_model_config.return_value = mock_config
    mock_get_model_name.return_value = "gpt-4v"
    mock_model_instance = MagicMock()
    mock_openai_vl_model.return_value = mock_model_instance

    result = get_vlm_model("tenant-1")

    mock_tenant_config_manager.get_model_config.assert_called_once_with(
        key="vlm_model_config",
        tenant_id="tenant-1"
    )
    mock_message_observer.assert_called_once_with()
    mock_openai_vl_model.assert_called_once_with(
        observer=mock_message_observer.return_value,
        model_id="gpt-4v",
        api_base="https://mock-api",
        api_key="secret",
        temperature=0.7,
        top_p=0.7,
        frequency_penalty=0.5,
        max_tokens=512,
        ssl_verify=True,
        model_factory=None,
        display_name=None,
        monitoring_identity=("tenant-1", None, "vlm"),
    )
    assert result == mock_model_instance


@patch_import_object_context(image_service_module, 'OpenAIVLModel')
@patch_import_object_context(image_service_module, 'MessageObserver')
@patch_import_object_context(image_service_module, 'get_model_name_from_config')
@patch_import_object_context(image_service_module, 'tenant_config_manager')
def test_get_vlm_model_with_none_config(mock_tenant_config_manager, mock_get_model_name, mock_message_observer, mock_openai_vl_model):
    """Return None when tenant config is None."""
    mock_tenant_config_manager.get_model_config.return_value = None
    mock_model_instance = MagicMock()
    mock_openai_vl_model.return_value = mock_model_instance

    result = get_vlm_model("tenant-3")

    # get_model_name_from_config should not be called because config is None
    mock_get_model_name.assert_not_called()
    # OpenAIVLModel should not be called when config is None
    mock_openai_vl_model.assert_not_called()
    assert result is None


@patch_import_object_context(image_service_module, 'get_vlm_model')
def test_get_image_understanding_model_uses_first_multimodal_slot(mock_get_vlm_model):
    """Ensure the image understanding alias keeps using the first multimodal slot."""
    mock_get_vlm_model.return_value = "image-understanding-model"

    result = get_image_understanding_model("tenant-1")

    mock_get_vlm_model.assert_called_once_with(tenant_id="tenant-1")
    assert result == "image-understanding-model"


@patch_import_object_context(image_service_module, 'OpenAIVLModel')
@patch_import_object_context(image_service_module, 'MessageObserver')
@patch_import_object_context(image_service_module, 'get_model_name_from_config')
@patch_import_object_context(image_service_module, 'tenant_config_manager')
def test_get_video_understanding_model_success(mock_tenant_config_manager, mock_get_model_name, mock_message_observer, mock_openai_vl_model):
    """Ensure video understanding tools use the third multimodal model slot."""
    mock_config = {
        "base_url": "https://mock-video-api",
        "api_key": "secret",
        "model_name": "video-model"
    }
    mock_tenant_config_manager.get_model_config.return_value = mock_config
    mock_get_model_name.return_value = "video-model"
    mock_model_instance = MagicMock()
    mock_openai_vl_model.return_value = mock_model_instance

    result = get_video_understanding_model("tenant-1")

    mock_tenant_config_manager.get_model_config.assert_called_once_with(
        key="video_model_config",
        tenant_id="tenant-1"
    )
    mock_openai_vl_model.assert_called_once()
    assert result == mock_model_instance


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/image.jpg", "https://example.com/image.jpg", "https://example.com/a b.png",
    "https://cdn.example.org/image.png?name=a%20b&token=synthetic",
    "https://aidp.intranet.company.local/files/123/img.jpg",
])
@pytest.mark.asyncio
async def test_proxy_image_impl_generic_source_is_not_delegated(url):
    response = {"success": True, "base64": "AQ==", "content_type": "image/png"}
    with patch_import_object_context(
        image_service_module, "fetch_image_content", new_callable=AsyncMock, return_value=response
    ) as fetch, patch_import_object_context(image_service_module.aiohttp, "ClientSession") as session:
        assert await proxy_image_impl(url) == response
    fetch.assert_awaited_once_with(url, user_id=None, tenant_id=None)
    session.assert_not_called()


@pytest.mark.asyncio
async def test_proxy_image_impl_propagates_source_failure():
    with patch_import_object_context(
        image_service_module, "fetch_image_content", new_callable=AsyncMock, side_effect=ValueError("invalid image")
    ):
        with pytest.raises(ValueError, match="invalid image"):
            await proxy_image_impl("https://example.com/image.png")


@pytest.mark.asyncio
async def test_proxy_image_impl_passes_object_identity():
    with patch_import_object_context(image_service_module, "fetch_image_content", new_callable=AsyncMock) as fetch:
        await proxy_image_impl("s3://files/attachments/u/image.png", user_id="u", tenant_id="t")
    fetch.assert_awaited_once_with("s3://files/attachments/u/image.png", user_id="u", tenant_id="t")
