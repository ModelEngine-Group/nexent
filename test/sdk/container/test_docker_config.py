# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for docker_config.py
Tests the DockerContainerConfig class
"""

import os
import sys
import pytest
from unittest.mock import patch, MagicMock
from nexent.container.docker_config import DockerContainerConfig


class TestDockerContainerConfig:
    """Test cases for DockerContainerConfig class"""

    def test_container_type_property(self):
        """Test container_type property returns 'docker'"""
        config = DockerContainerConfig()
        
        assert config.container_type == "docker"

    def test_base_url_property_cached(self):
        """Test that base_url property is cached"""
        config = DockerContainerConfig()

        url1 = config.base_url
        url2 = config.base_url

        assert url1 == url2
        assert config._base_url is not None



    @patch('sys.platform', 'linux')
    def test_base_url_unix_default_socket(self):
        """Test base_url uses Unix default socket path"""
        config = DockerContainerConfig()
        
        assert config.base_url == "unix:///var/run/docker.sock"

    @patch('sys.platform', 'win32')
    def test_normalize_base_url_windows_empty(self):
        """Test _normalize_base_url on Windows with empty value"""
        config = DockerContainerConfig()
        result = config._normalize_base_url("")
        
        assert result == "npipe:////./pipe/docker_engine"

    @patch('sys.platform', 'win32')
    def test_normalize_base_url_windows_other_value(self):
        """Test _normalize_base_url on Windows with other value"""
        config = DockerContainerConfig()
        result = config._normalize_base_url("some-value")
        
        assert result == "npipe://some-value"

    @patch('sys.platform', 'linux')
    def test_normalize_base_url_unix_empty(self):
        """Test _normalize_base_url on Unix with empty value"""
        config = DockerContainerConfig()
        result = config._normalize_base_url("")
        
        assert result == "unix:///var/run/docker.sock"

    @patch('sys.platform', 'linux')
    def test_normalize_base_url_unix_relative_path(self):
        """Test _normalize_base_url on Unix with relative path"""
        config = DockerContainerConfig()
        result = config._normalize_base_url("relative/path")
        
        assert result == "relative/path"

    @patch('sys.platform', 'linux')
    def test_normalize_base_url_unix_with_scheme(self):
        """Test _normalize_base_url on Unix with existing scheme"""
        config = DockerContainerConfig()
        result = config._normalize_base_url("unix:///var/run/docker.sock")
        
        assert result == "unix:///var/run/docker.sock"

    def test_validate_always_passes(self):
        """Test validate method always passes (no validation errors)"""
        config = DockerContainerConfig()
        
        # Should not raise any exception
        config.validate()
