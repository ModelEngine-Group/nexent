# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Native imports shared by Jiuwen preparation and Runtime startup."""

from openjiuwen.core.foundation.tool import LocalFunction
from openjiuwen.core.single_agent import AgentCard
from openjiuwen.harness.factory import create_deep_agent

from nexent.core.agents.cores.jiuwen.collaboration import CollaborationAgent, create_collaboration_host


__all__ = ["AgentCard", "CollaborationAgent", "LocalFunction", "create_collaboration_host", "create_deep_agent"]
