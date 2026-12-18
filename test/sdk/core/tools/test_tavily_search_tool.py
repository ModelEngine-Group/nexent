# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest
from unittest.mock import MagicMock, patch
import json
import os
from datetime import datetime

# Create all necessary mocks
mock_tavily_client = MagicMock()
mock_tavily = MagicMock()
mock_tavily.TavilyClient = mock_tavily_client

mock_aiohttp = MagicMock()
mock_aiohttp.ClientSession = MagicMock()

# Use module-level mocks
module_mocks = {
    'tavily': mock_tavily,
    'aiohttp': mock_aiohttp
}

# Apply mocks
with patch.dict('sys.modules', module_mocks):
    # Import all required modules
    from sdk.nexent.core.utils.observer import MessageObserver, ProcessType
    # Import target module
    from sdk.nexent.core.tools.tavily_search_tool import TavilySearchTool


@pytest.fixture
def mock_observer():
    observer = MagicMock(spec=MessageObserver)
    observer.lang = "en"
    return observer


@pytest.fixture
def tavily_search_tool(mock_observer):
    # Reset all mock objects
    mock_tavily_client.reset_mock()

    tavily_api_key = "test_api_key"
    with patch('tavily.TavilyClient', return_value=mock_tavily_client):
        tool = TavilySearchTool(
            tavily_api_key=tavily_api_key,
            observer=mock_observer,
            max_results=3,
            image_filter=True
        )

        # Directly set a mock object for tool.tavily
        tool.tavily = mock_tavily_client

    # Set environment variables
    os.environ["DATA_PROCESS_SERVICE"] = "http://test-service"
    tool.data_process_service = "http://test-service"

    return tool


def create_mock_tavily_search_result(count=3):
    """Helper method to create mock Tavily search results"""
    results = []
    for i in range(count):
        result = {
            "title": f"Test Title {i}",
            "url": f"https://example.com/{i}",
            "content": f"This is test content {i}",
            "published_date": datetime.now().isoformat(),
            "score": 0.9 - i * 0.1
        }
        results.append(result)

    mock_response = {
        "results": results,
        "images": [f"https://example.com/image{i}.jpg" for i in range(count)]
    }
    return mock_response


def test_forward_no_results(tavily_search_tool):
    """Test forward method with no search results"""
    # Configure empty results mock
    mock_response = {
        "results": [],
        "images": []
    }
    mock_tavily_client.search.return_value = mock_response

    # Call method and check for exception
    with pytest.raises(Exception) as excinfo:
        tavily_search_tool.forward("test query")

    assert 'No results found' in str(excinfo.value)


def test_forward_without_observer(tavily_search_tool):
    """Test forward method without an observer"""
    # Mock _filter_images method to prevent creating unawaited coroutines
    with patch.object(tavily_search_tool, '_filter_images'), \
        patch.object(TavilySearchTool, 'forward', wraps=tavily_search_tool.forward) as wrapped_forward:
        # Directly set observer to None
        # Note: This is not recommended in production code, only for testing
        wrapped_forward.__defaults__ = (None,)

        # Configure mock and call method
        mock_results = create_mock_tavily_search_result(2)
        mock_tavily_client.search.return_value = mock_results

        # Call method with parameters directly
        result = wrapped_forward("test query")

    # Verify results were processed
    search_results = json.loads(result)
    assert len(search_results) == 2

    # Verify Tavily search was called
    mock_tavily_client.search.assert_called_with(
        query="test query",
        max_results=3,
        include_images=True
    )


def test_image_filter_disabled(tavily_search_tool, mock_observer):
    """Test behavior when image filtering is disabled"""
    # Disable image filtering
    tavily_search_tool.image_filter = False

    # Configure mock
    mock_results = create_mock_tavily_search_result(1)
    mock_tavily_client.search.return_value = mock_results

    # Call method
    tavily_search_tool.forward("test query")

    # Verify images were sent to observer without filtering
    expected_images = ["https://example.com/image0.jpg"]
    mock_observer.add_message.assert_any_call("", ProcessType.PICTURE_WEB,
                                              json.dumps({"images_url": expected_images}, ensure_ascii=False))


def test_data_process_service_comes_from_parameter(mock_observer, monkeypatch):
    """The SDK must take data_process_service as a parameter, not read the environment"""
    monkeypatch.setenv("DATA_PROCESS_SERVICE", "http://from-env")
    with patch('tavily.TavilyClient', return_value=mock_tavily_client):
        tool = TavilySearchTool(tavily_api_key="k", observer=mock_observer,
                                data_process_service="http://from-param")
        default_tool = TavilySearchTool(tavily_api_key="k", observer=mock_observer)

    assert tool.data_process_service == "http://from-param"
    assert default_tool.data_process_service is None
