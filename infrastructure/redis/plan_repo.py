# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Plan persistence layer: Redis primary + local memory fallback.

Runtime-owned plan persistence. Redis client is passed in from the backend
(via the host planning context), not created from environment variables.
"""

import hashlib
import json
import logging
import threading
from typing import Optional

logger = logging.getLogger(__name__)


class PlanRepo:
    """Stores agent plans in Redis with local memory fallback."""

    PLAN_KEY_PREFIX = "plan"
    DEFAULT_TTL_SECONDS = 86400  # 24 hours

    def __init__(
        self,
        redis_client=None,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ):
        """
        Args:
            redis_client: redis.Redis instance. If None, uses local memory only.
            ttl_seconds: TTL for plan keys in Redis.
        """
        self._redis = redis_client
        self._ttl = ttl_seconds
        self._local: dict[str, dict] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _make_key(conversation_id: int, user_id: str) -> str:
        return f"{conversation_id}:{user_id}"

    @staticmethod
    def _make_redis_key(conversation_id: int, user_id: str) -> str:
        return f"plan:{conversation_id}:{user_id}"

    def save(
        self,
        plan_dict: dict,
        conversation_id: int,
        user_id: str,
        status: str = "active",
    ) -> None:
        """Persist a plan. Writes to Redis if available, otherwise local memory."""
        key = self._make_key(conversation_id, user_id)
        with self._lock:
            self._local[key] = plan_dict

        if self._redis is not None:
            try:
                self._redis.setex(
                    self._make_redis_key(conversation_id, user_id),
                    self._ttl,
                    json.dumps(plan_dict, ensure_ascii=False),
                )
            except Exception as e:
                logger.warning(f"Redis save failed, using local memory: {e}")

    def load(self, conversation_id: int, user_id: str) -> Optional[dict]:
        """Load a plan. Tries Redis first, falls back to local memory."""
        key = self._make_key(conversation_id, user_id)

        if self._redis is not None:
            try:
                data = self._redis.get(self._make_redis_key(conversation_id, user_id))
                if data:
                    plan = json.loads(data)
                    with self._lock:
                        self._local[key] = plan
                    return plan
            except Exception as e:
                logger.warning(f"Redis load failed, falling back to local memory: {e}")

        with self._lock:
            return self._local.get(key)

    def delete(
        self,
        conversation_id: int,
        user_id: str,
        status: str = "completed",
    ) -> None:
        """Delete a plan from both Redis and local memory."""
        key = self._make_key(conversation_id, user_id)

        with self._lock:
            self._local.pop(key, None)

        if self._redis is not None:
            try:
                self._redis.delete(self._make_redis_key(conversation_id, user_id))
            except Exception as e:
                logger.warning(f"Redis delete failed: {e}")

    def update_step(
        self,
        conversation_id: int,
        user_id: str,
        step_id: str,
        status: str,
    ) -> None:
        """Update a single step's status within a stored plan."""
        plan = self.load(conversation_id, user_id)
        if plan is None:
            return
        for step in plan.get("steps", []):
            if step.get("id") == step_id:
                step["status"] = status
                break
        self.save(plan, conversation_id, user_id, status="active")

    @staticmethod
    def checkpoint_key(scope: dict) -> str:
        """Use an opaque exact owner scope, independent of legacy conversation keys."""
        required = {"tenant_id", "user_id", "conversation_id", "run_id", "invocation_id"}
        if set(scope) != required or any(value is None or str(value) == "" for value in scope.values()):
            raise ValueError("Incomplete trusted plan scope")
        digest = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
        return "plan:run:" + digest

    def save_checkpoint(self, scope: dict, revision: int, plan: dict) -> bool:
        """Atomically replace a complete checkpoint; failures cannot enable recovery."""
        if self._redis is None:
            return False
        try:
            return bool(
                self._redis.setex(
                    self.checkpoint_key(scope),
                    self._ttl,
                    json.dumps({"scope": scope, "revision": revision, "plan": plan}, ensure_ascii=False),
                )
            )
        except Exception:
            logger.warning("Plan checkpoint save failed", exc_info=False)
            return False

    def load_checkpoint(self, scope: dict, revision: int, plan_id: str) -> Optional[dict]:
        """Require the live owner's latest successful checkpoint, never legacy fallback."""
        if self._redis is None:
            return None
        try:
            raw = self._redis.get(self.checkpoint_key(scope))
            if not raw or len(raw) > 32768:
                return None
            data = json.loads(raw)
            if (
                not isinstance(data, dict)
                or set(data) != {"scope", "revision", "plan"}
                or json.dumps(data.get("scope"), sort_keys=True) != json.dumps(scope, sort_keys=True)
                or type(data.get("revision")) is not int
                or data["revision"] != revision
            ):
                return None
            plan = data.get("plan")
            return plan if isinstance(plan, dict) and plan.get("plan_id") == plan_id else None
        except Exception:
            logger.warning("Plan checkpoint load failed", exc_info=False)
            return None
