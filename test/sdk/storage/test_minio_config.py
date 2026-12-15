# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for minio_config.py
Tests the MinIOStorageConfig class
"""

import pytest
from nexent.storage.minio_config import MinIOStorageConfig
from nexent.storage.storage_client_base import StorageType


class TestMinIOStorageConfig:
    """Test cases for MinIOStorageConfig class"""

    def test_validate_success(self):
        """Test validation with all required parameters"""
        config = MinIOStorageConfig(
            endpoint="http://localhost:9000",
            access_key="minioadmin",
            secret_key="minioadmin"
        )
        
        # Should not raise any exception
        config.validate()

    def test_validate_none_endpoint(self):
        """Test validation fails when endpoint is None"""
        config = MinIOStorageConfig(
            endpoint=None,
            access_key="minioadmin",
            secret_key="minioadmin"
        )
        
        with pytest.raises(ValueError, match="endpoint is required"):
            config.validate()

    def test_validate_none_access_key(self):
        """Test validation fails when access_key is None"""
        config = MinIOStorageConfig(
            endpoint="http://localhost:9000",
            access_key=None,
            secret_key="minioadmin"
        )
        
        with pytest.raises(ValueError, match="access_key is required"):
            config.validate()

    def test_validate_none_secret_key(self):
        """Test validation fails when secret_key is None"""
        config = MinIOStorageConfig(
            endpoint="http://localhost:9000",
            access_key="minioadmin",
            secret_key=None
        )
        
        with pytest.raises(ValueError, match="secret_key is required"):
            config.validate()

    def test_property_access_after_init(self):
        """Test that properties can be accessed after initialization"""
        config = MinIOStorageConfig(
            endpoint="http://localhost:9000",
            access_key="key1",
            secret_key="secret1",
            region="us-west-2",
            default_bucket="bucket1",
            secure=False
        )
        
        # Test all properties are accessible
        assert config.storage_type == StorageType.MINIO
        assert config.endpoint == "http://localhost:9000"
        assert config.access_key == "key1"
        assert config.secret_key == "secret1"
        assert config.region == "us-west-2"
        assert config.default_bucket == "bucket1"
        assert config.secure is False
