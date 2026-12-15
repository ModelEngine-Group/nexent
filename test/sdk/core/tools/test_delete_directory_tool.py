# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest
from unittest.mock import MagicMock, patch
import json
import os
import tempfile
import shutil

# Import target module
from sdk.nexent.core.utils.observer import MessageObserver, ProcessType
from sdk.nexent.core.tools.delete_directory_tool import DeleteDirectoryTool


@pytest.fixture
def mock_observer():
    """Create a mock observer for testing"""
    observer = MagicMock(spec=MessageObserver)
    observer.lang = "en"
    return observer


@pytest.fixture
def temp_workspace():
    """Create a temporary workspace directory for testing"""
    temp_dir = tempfile.mkdtemp()
    yield temp_dir
    # Cleanup after test
    shutil.rmtree(temp_dir, ignore_errors=True)


@pytest.fixture
def delete_directory_tool(mock_observer, temp_workspace):
    """Create DeleteDirectoryTool instance for testing"""
    tool = DeleteDirectoryTool(
        init_path=temp_workspace,
        observer=mock_observer
    )
    return tool


@pytest.fixture
def delete_directory_tool_no_observer(temp_workspace):
    """Create DeleteDirectoryTool instance without observer for testing"""
    tool = DeleteDirectoryTool(
        init_path=temp_workspace,
        observer=None
    )
    return tool


class TestDeleteDirectoryTool:
    """Test DeleteDirectoryTool functionality"""

    def test_init_with_whitespace_only_raises_error(self):
        """Test initialization with whitespace-only string raises ValueError"""
        with pytest.raises(ValueError) as excinfo:
            DeleteDirectoryTool(init_path="   ")

        assert "init_path cannot be empty" in str(excinfo.value)

    def test_validate_path_with_dot_components(self, delete_directory_tool, temp_workspace):
        """Test validation of path with dot components"""
        # Test with '..' that goes outside workspace
        malicious_path = "../../etc/passwd"

        with pytest.raises(Exception) as excinfo:
            delete_directory_tool._validate_path(malicious_path)

        assert "Permission denied" in str(excinfo.value)

    def test_validate_path_workspace_root_protection(self, delete_directory_tool, temp_workspace):
        """Test protection against deleting workspace root"""
        with pytest.raises(Exception) as excinfo:
            delete_directory_tool._validate_path(temp_workspace)

        assert "Permission denied" in str(excinfo.value)
        assert "Cannot delete the workspace root directory" in str(
            excinfo.value)

    def test_forward_success_large_directory_warning(self, delete_directory_tool, temp_workspace):
        """Test successful deletion with large directory warning"""
        directory_path = "large_dir"
        abs_path = os.path.join(temp_workspace, directory_path)

        # Create directory with many files (>100)
        os.makedirs(abs_path, exist_ok=True)
        for i in range(101):
            with open(os.path.join(abs_path, f"file{i}.txt"), 'w') as f:
                f.write(f"test content {i}")

        result = delete_directory_tool.forward(directory_path)

        # Parse result
        result_data = json.loads(result)

        # Verify directory was deleted
        assert not os.path.exists(abs_path)

        # Verify warning message was sent
        delete_directory_tool.observer.add_message.assert_any_call(
            "", ProcessType.OTHER, "Warning: Deleting large directory with 101 items"
        )

    def test_forward_whitespace_path(self, delete_directory_tool):
        """Test forward with whitespace-only directory path"""
        with pytest.raises(Exception) as excinfo:
            delete_directory_tool.forward("   ")

        assert "Directory path cannot be empty" in str(excinfo.value)

    def test_forward_directory_not_exists(self, delete_directory_tool):
        """Test forward when directory does not exist"""
        with pytest.raises(Exception) as excinfo:
            delete_directory_tool.forward("nonexistent_dir")

        assert "Directory does not exist" in str(excinfo.value)

    def test_forward_path_is_file(self, delete_directory_tool, temp_workspace):
        """Test forward when path is a file, not directory"""
        file_path = "test_file.txt"
        abs_path = os.path.join(temp_workspace, file_path)

        # Create a file instead of directory
        with open(abs_path, 'w') as f:
            f.write("test content")

        with pytest.raises(Exception) as excinfo:
            delete_directory_tool.forward(file_path)

        assert "Path is not a directory" in str(excinfo.value)
        assert "Use delete_file tool for files" in str(excinfo.value)

    def test_forward_permission_error(self, delete_directory_tool, temp_workspace):
        """Test forward with permission error"""
        directory_path = "test_dir"
        abs_path = os.path.join(temp_workspace, directory_path)

        # Create directory first
        os.makedirs(abs_path, exist_ok=True)

        with patch('shutil.rmtree', side_effect=PermissionError("Permission denied")):
            with pytest.raises(Exception) as excinfo:
                delete_directory_tool.forward(directory_path)

        assert "Permission denied" in str(excinfo.value)
        assert "Check directory permissions" in str(excinfo.value)

    def test_forward_os_error(self, delete_directory_tool, temp_workspace):
        """Test forward with OS error"""
        directory_path = "test_dir"
        abs_path = os.path.join(temp_workspace, directory_path)

        # Create directory first
        os.makedirs(abs_path, exist_ok=True)

        with patch('shutil.rmtree', side_effect=OSError("OS error")):
            with pytest.raises(Exception) as excinfo:
                delete_directory_tool.forward(directory_path)

        assert "OS error" in str(excinfo.value)

    def test_forward_without_observer(self, delete_directory_tool_no_observer, temp_workspace):
        """Test forward method without observer"""
        directory_path = "test_dir"
        abs_path = os.path.join(temp_workspace, directory_path)

        # Create directory first
        os.makedirs(abs_path, exist_ok=True)

        result = delete_directory_tool_no_observer.forward(directory_path)

        # Parse result
        result_data = json.loads(result)

        # Verify directory was deleted
        assert not os.path.exists(abs_path)
        assert result_data["status"] == "success"
