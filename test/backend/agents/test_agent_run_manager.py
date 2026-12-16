# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import threading
from unittest.mock import Mock

import pytest

from runtime.executions import (
    AgentRunAlreadyActiveError,
    AgentRunConcurrencyExceededError,
    AgentRunManager,
    agent_run_manager,
)


class TestAgentRunManager:
    def setup_method(self):
        """Reset manager before each test"""
        # Create a fresh instance for testing
        self.manager = AgentRunManager()
        # Clear any existing state
        self.manager.agent_runs.clear()
        self.manager._reservations.clear()
        self.manager._agent_capacity_counts.clear()
        self.manager._agent_capacity_tokens.clear()

    def test_singleton_pattern(self):
        """Test that AgentRunManager is a singleton"""
        manager1 = AgentRunManager()
        manager2 = AgentRunManager()
        assert manager1 is manager2

    def test_get_run_key(self):
        """Test _get_run_key method generates correct keys"""
        key1 = self.manager._get_run_key(123, "user1")
        key2 = self.manager._get_run_key(456, "user1")
        key3 = self.manager._get_run_key(123, "user2")

        assert key1 == "user1:123"
        assert key2 == "user1:456"
        assert key3 == "user2:123"
        assert key1 != key2
        assert key1 != key3
        assert key2 != key3

    def test_register_agent_run(self):
        """Test registering an agent run"""
        conversation_id = 123
        user_id = "user1"
        mock_run_info = Mock()

        self.manager.register_agent_run(conversation_id, mock_run_info, user_id)

        # Check that the run is registered with correct key
        run_key = f"{user_id}:{conversation_id}"
        assert run_key in self.manager.agent_runs
        assert self.manager.agent_runs[run_key] == mock_run_info

    def test_unregister_agent_run(self):
        """Test unregistering an agent run"""
        conversation_id = 123
        user_id = "user1"
        mock_run_info = Mock()

        # Register first
        self.manager.register_agent_run(conversation_id, mock_run_info, user_id)
        run_key = f"{user_id}:{conversation_id}"
        assert run_key in self.manager.agent_runs

        # Then unregister
        self.manager.unregister_agent_run(conversation_id, user_id)
        assert run_key not in self.manager.agent_runs

    def test_get_agent_run_info(self):
        """Test getting agent run info"""
        conversation_id = 123
        user_id = "user1"
        mock_run_info = Mock()

        # Initially no run info
        assert self.manager.get_agent_run_info(conversation_id, user_id) is None

        # Register a run
        self.manager.register_agent_run(conversation_id, mock_run_info, user_id)

        # Should return the registered run info
        retrieved_info = self.manager.get_agent_run_info(conversation_id, user_id)
        assert retrieved_info == mock_run_info

    def test_global_instance(self):
        """Test that the global agent_run_manager instance works"""
        conversation_id = 123
        user_id = "user1"
        mock_run_info = Mock()

        # Use the global instance
        agent_run_manager.register_agent_run(conversation_id, mock_run_info, user_id)

        # Should be able to retrieve it
        retrieved_info = agent_run_manager.get_agent_run_info(conversation_id, user_id)
        assert retrieved_info == mock_run_info

        # Should be able to stop it
        result = agent_run_manager.stop_agent_run(conversation_id, user_id)
        assert result is True

        # Clean up
        agent_run_manager.unregister_agent_run(conversation_id, user_id)

    def test_key_generation_edge_cases(self):
        """Test _get_run_key with edge cases"""
        # Test with empty string user_id
        key1 = self.manager._get_run_key(123, "")
        assert key1 == ":123"

        # Test with special characters in user_id
        key2 = self.manager._get_run_key(123, "user:with:colons")
        assert key2 == "user:with:colons:123"

        # Test with negative conversation_id
        key3 = self.manager._get_run_key(-1, "user1")
        assert key3 == "user1:-1"

        # Test with zero conversation_id
        key4 = self.manager._get_run_key(0, "user1")
        assert key4 == "user1:0"

    def test_reservation_blocks_competing_run_until_registered(self):
        conversation_id = 123
        user_id = "user1"
        run_info = Mock()

        token = self.manager.reserve_agent_run(conversation_id, user_id)

        with pytest.raises(AgentRunAlreadyActiveError):
            self.manager.reserve_agent_run(conversation_id, user_id)
        with pytest.raises(AgentRunAlreadyActiveError):
            self.manager.register_agent_run(conversation_id, Mock(), user_id)

        self.manager.register_agent_run(
            conversation_id,
            run_info,
            user_id,
            reservation_token=token,
        )
        assert self.manager.get_agent_run_info(conversation_id, user_id) is run_info

    def test_release_agent_run_reservation_requires_matching_token(self):
        conversation_id = 123
        user_id = "user1"
        token = self.manager.reserve_agent_run(conversation_id, user_id)

        assert (
            self.manager.release_agent_run_reservation(
                conversation_id, user_id, "stale-token"
            )
            is False
        )
        assert (
            self.manager.release_agent_run_reservation(conversation_id, user_id, token)
            is True
        )
        assert (
            self.manager.release_agent_run_reservation(conversation_id, user_id, token)
            is False
        )

    def test_stale_run_cannot_unregister_current_owner(self):
        conversation_id = 123
        user_id = "user1"
        current_run = Mock()
        stale_run = Mock()
        self.manager.register_agent_run(conversation_id, current_run, user_id)

        removed = self.manager.unregister_agent_run(
            conversation_id,
            user_id,
            agent_run_info=stale_run,
        )

        assert removed is False
        assert self.manager.get_agent_run_info(conversation_id, user_id) is current_run

    def test_context_manager_lifecycle_is_not_owned_by_run_manager(self):
        """AgentRunManager tracks executions but never constructs mutable context state."""
        assert not hasattr(self.manager, "create_context_manager")
        assert not hasattr(self.manager, "clear_conversation_context_manager")
        assert not hasattr(self.manager, "_conversation_context_managers")
        assert not hasattr(self.manager, "_conversation_run_counts")

    def test_ut_be_tlm_033_agent_capacity_isolated_and_released(self):
        """UT-BE-TLM-033 limits admitted runs independently per agent id."""
        first = self.manager.reserve_agent_capacity(agent_id=7, max_concurrent_runs=2)
        second = self.manager.reserve_agent_capacity(agent_id=7, max_concurrent_runs=2)

        with pytest.raises(AgentRunConcurrencyExceededError):
            self.manager.reserve_agent_capacity(agent_id=7, max_concurrent_runs=2)

        other = self.manager.reserve_agent_capacity(agent_id=8, max_concurrent_runs=2)
        assert self.manager.release_agent_capacity(first) is True
        replacement = self.manager.reserve_agent_capacity(agent_id=7, max_concurrent_runs=2)
        assert self.manager.release_agent_capacity(first) is False

        assert self.manager.release_agent_capacity(second) is True
        assert self.manager.release_agent_capacity(other) is True
        assert self.manager.release_agent_capacity(replacement) is True
        assert self.manager.get_agent_capacity_count(7) == 0
        assert self.manager.get_agent_capacity_count(8) == 0

    def test_ut_be_tlm_033_agent_capacity_requires_positive_limit(self):
        """UT-BE-TLM-033 rejects an invalid per-agent capacity policy."""
        with pytest.raises(ValueError, match="max_concurrent_runs"):
            self.manager.reserve_agent_capacity(agent_id=7, max_concurrent_runs=0)
