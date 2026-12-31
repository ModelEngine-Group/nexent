# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest
from unittest.mock import MagicMock, patch
import json
import os
import tempfile
import shutil

# Import target module
from sdk.nexent.core.utils.observer import MessageObserver, ProcessType
from sdk.nexent.core.tools.delete_file_tool import DeleteFileTool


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
def delete_file_tool(mock_observer, temp_workspace):
    """Create DeleteFileTool instance for testing"""
    tool = DeleteFileTool(
        init_path=temp_workspace,
        observer=mock_observer
    )
    return tool


@pytest.fixture
def delete_file_tool_no_observer(temp_workspace):
    """Create DeleteFileTool instance without observer for testing"""
    tool = DeleteFileTool(
        init_path=temp_workspace,
        observer=None
    )
    return tool


class TestDeleteFileTool:
    """Test DeleteFileTool functionality"""

    def test_init_with_whitespace_only_raises_error(self):
        """Test initialization with whitespace-only string raises ValueError"""
        with pytest.raises(ValueError) as excinfo:
            DeleteFileTool(init_path="   ")

        assert "init_path cannot be empty" in str(excinfo.value)

    def test_validate_absolute_path_outside_workspace(self, delete_file_tool):
        """Test validation of absolute path outside workspace"""
        outside_path = "/tmp/outside_workspace.txt"

        with pytest.raises(Exception) as excinfo:
            delete_file_tool._validate_path(outside_path)

        assert "Permission denied" in str(excinfo.value)
        assert "outside the allowed area" in str(excinfo.value)

    def test_forward_whitespace_path(self, delete_file_tool):
        """Test forward with whitespace-only file path"""
        with pytest.raises(Exception) as excinfo:
            delete_file_tool.forward("   ")

        assert "File path cannot be empty" in str(excinfo.value)

    def test_forward_file_not_exists(self, delete_file_tool):
        """Test forward when file does not exist"""
        with pytest.raises(Exception) as excinfo:
            delete_file_tool.forward("nonexistent_file.txt")

        assert "File does not exist" in str(excinfo.value)

    def test_forward_path_is_directory(self, delete_file_tool, temp_workspace):
        """Test forward when path is a directory, not file"""
        dir_path = "test_dir"
        abs_path = os.path.join(temp_workspace, dir_path)

        # Create a directory instead of file
        os.makedirs(abs_path, exist_ok=True)

        with pytest.raises(Exception) as excinfo:
            delete_file_tool.forward(dir_path)

        assert "Path is not a file" in str(excinfo.value)
        assert "This tool only deletes files, not directories" in str(
            excinfo.value)

    def test_forward_permission_error(self, delete_file_tool, temp_workspace):
        """Test forward with permission error"""
        file_path = "test_file.txt"
        abs_path = os.path.join(temp_workspace, file_path)

        # Create file first
        with open(abs_path, 'w') as f:
            f.write("test content")

        with patch('os.remove', side_effect=PermissionError("Permission denied")):
            with pytest.raises(Exception) as excinfo:
                delete_file_tool.forward(file_path)

        assert "Permission denied" in str(excinfo.value)
        assert "Check file permissions" in str(excinfo.value)

    def test_forward_is_directory_error(self, delete_file_tool, temp_workspace):
        """Test forward with IsADirectoryError"""
        file_path = "test_file.txt"
        abs_path = os.path.join(temp_workspace, file_path)

        # Create file first
        with open(abs_path, 'w') as f:
            f.write("test content")

        with patch('os.remove', side_effect=IsADirectoryError("Is a directory")):
            with pytest.raises(Exception) as excinfo:
                delete_file_tool.forward(file_path)

        assert "Cannot delete directory" in str(excinfo.value)
        assert "This tool only deletes individual files" in str(excinfo.value)

    def test_forward_os_error(self, delete_file_tool, temp_workspace):
        """Test forward with OS error"""
        file_path = "test_file.txt"
        abs_path = os.path.join(temp_workspace, file_path)

        # Create file first
        with open(abs_path, 'w') as f:
            f.write("test content")

        with patch('os.remove', side_effect=OSError("OS error")):
            with pytest.raises(Exception) as excinfo:
                delete_file_tool.forward(file_path)

        assert "OS error" in str(excinfo.value)

    def test_forward_without_observer(self, delete_file_tool_no_observer, temp_workspace):
        """Test forward method without observer"""
        file_path = "test_file.txt"
        abs_path = os.path.join(temp_workspace, file_path)

        # Create file first
        with open(abs_path, 'w') as f:
            f.write("test content")

        result = delete_file_tool_no_observer.forward(file_path)

        # Parse result
        result_data = json.loads(result)

        # Verify file was deleted
        assert not os.path.exists(abs_path)
        assert result_data["status"] == "success"

    def test_forward_chinese_language_observer(self, delete_file_tool, temp_workspace):
        """Test forward with Chinese language observer"""
        # Set observer language to Chinese
        delete_file_tool.observer.lang = "zh"

        file_path = "test_file.txt"
        abs_path = os.path.join(temp_workspace, file_path)

        # Create file first
        with open(abs_path, 'w') as f:
            f.write("test content")

        # Verify Chinese warning message for protected file
        protected_file_path = "passwd.txt"
        protected_abs_path = os.path.join(temp_workspace, protected_file_path)
        with open(protected_abs_path, 'w') as f:
            f.write("test content")

        delete_file_tool.forward(protected_file_path)
        delete_file_tool.observer.add_message.assert_any_call(
            "", ProcessType.OTHER, "警告：正在删除可能重要的文件: passwd.txt"
        )
