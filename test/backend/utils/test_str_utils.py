# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import pytest
from nexent.core.models.response_text import remove_think_blocks
from infrastructure.rdb.serialization import convert_list_to_string


class TestStrUtils:
    """Test str_utils module functions"""

    def test_remove_think_blocks_with_opening_tag_only(self):
        """Only opening tag: no closing tag -> no removal"""
        text = "This text has <think>some thinking content"
        result = remove_think_blocks(text)
        assert result == text  # unchanged

    def test_remove_think_blocks_with_closing_tag_only(self):
        """Only closing tag: no opening tag -> no removal"""
        text = ""
        result = remove_think_blocks(text)
        assert result == text  # unchanged

    def test_convert_list_to_string_none_input(self):
        """None input should return empty string"""
        result = convert_list_to_string(None)
        assert result == ""

    def test_convert_list_to_string_zero_and_negative(self):
        """Zero and negative numbers should be handled correctly"""
        result = convert_list_to_string([0, -1, 5])
        assert result == "0,-1,5"


if __name__ == "__main__":
    pytest.main()
