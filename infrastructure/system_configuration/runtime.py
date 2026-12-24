# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Redis-triggered, database-reconciled immutable system configuration snapshots."""

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass

from contracts.system.settings_catalog import (
    DEFAULT_CATALOG,
    ConfigValue,
    SystemConfigurationSnapshot,
)

logger = logging.getLogger(__name__)

CONFIGURATION_CHANNEL = "nexent:system-configuration"
CONFIGURATION_CHANGED = "configuration_changed"
SnapshotListener = Callable[
    [SystemConfigurationSnapshot | None, SystemConfigurationSnapshot],
    Awaitable[None] | None,
]


class ConfigurationNotReadyError(RuntimeError):
    """Indicate that no valid database snapshot is available locally."""


@dataclass
class _ListenerState:
    listener: SnapshotListener
    failures: int = 0
    previous: SystemConfigurationSnapshot | None = None


def _listener_name(listener: SnapshotListener) -> str:
    name = getattr(listener, "__qualname__", None)
    return name if isinstance(name, str) else type(listener).__name__


class SystemConfigurationRuntime:
    def __init__(
        self,
        *,
        loader: Callable[[], Awaitable[Mapping[str, ConfigValue]]],
        redis_factory: Callable | None = None,
        normal_interval: float = 5.0,
        disconnected_interval: float = 2.0,
        max_listener_retries: int = 3,
    ) -> None:
        if max_listener_retries < 0:
            raise ValueError("max_listener_retries must not be negative")
        self._loader = loader
        self._redis_factory = redis_factory or self._default_redis_factory
        self._normal_interval = normal_interval
        self._disconnected_interval = disconnected_interval
        self._max_listener_retries = max_listener_retries
        self._snapshot: SystemConfigurationSnapshot | None = None
        self._refresh_lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._redis = None
        self._pubsub = None
        self._listeners: dict[object, _ListenerState] = {}

    @staticmethod
    def _default_redis_factory():
        from contracts.constants.environment import REDIS_URL
        from redis.asyncio import Redis

        return Redis.from_url(
            REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=7,
        )

    def get_snapshot(self) -> SystemConfigurationSnapshot:
        if self._snapshot is None:
            raise ConfigurationNotReadyError(
                "No valid system configuration snapshot is available"
            )
        return self._snapshot

    @property
    def is_ready(self) -> bool:
        """Report whether at least one valid database snapshot was loaded."""
        return self._snapshot is not None

    def store_snapshot(self, values: Mapping[str, ConfigValue]) -> None:
        """Validate and publish a snapshot for synchronous command consumers."""
        self._snapshot = DEFAULT_CATALOG.build_snapshot(values)

    def add_listener(self, listener: SnapshotListener) -> Callable[[], None]:
        """Register a listener that is called only after a changed snapshot is published."""
        token = object()
        self._listeners[token] = _ListenerState(listener)

        def unsubscribe() -> None:
            self._listeners.pop(token, None)

        return unsubscribe

    @property
    def listener_failures(self) -> dict[str, int]:
        """Expose listeners that failed to apply the current snapshot."""
        return {
            _listener_name(state.listener): state.failures
            for state in self._listeners.values()
            if state.failures
        }

    async def refresh(self) -> bool:
        async with self._refresh_lock:
            try:
                values = await self._loader()
                snapshot = DEFAULT_CATALOG.build_snapshot(values)
            except Exception:  # noqa: BLE001 - retain the last valid snapshot
                logger.error(
                    "System configuration refresh failed; retaining the last valid snapshot"
                )
                return False
            previous, self._snapshot = self._snapshot, snapshot
            if previous is None or previous.values != snapshot.values:
                await self._notify_listeners(previous, snapshot)
            else:
                await self._retry_failed_listeners(snapshot)
            return True

    async def _notify_listeners(
        self,
        previous: SystemConfigurationSnapshot | None,
        current: SystemConfigurationSnapshot,
    ) -> None:
        for state in tuple(self._listeners.values()):
            state.previous = previous
            state.failures = 0
            await self._apply_listener(state, previous, current)

    async def _retry_failed_listeners(
        self, current: SystemConfigurationSnapshot
    ) -> None:
        for state in tuple(self._listeners.values()):
            if state.failures == 0 or state.failures > self._max_listener_retries:
                continue
            await self._apply_listener(state, state.previous, current)

    async def _apply_listener(
        self,
        state: _ListenerState,
        previous: SystemConfigurationSnapshot | None,
        current: SystemConfigurationSnapshot,
    ) -> None:
        try:
            result = state.listener(previous, current)
            if inspect.isawaitable(result):
                await result
        except Exception:  # noqa: BLE001 - a listener cannot invalidate the snapshot
            state.failures += 1
            logger.exception(
                "System configuration listener failed: %s (attempt %d)",
                _listener_name(state.listener),
                state.failures,
            )
            if state.failures == self._max_listener_retries + 1:
                logger.error(
                    "System configuration listener retries exhausted: %s; "
                    "waiting for the next configuration change",
                    _listener_name(state.listener),
                )
            return
        state.failures = 0
        state.previous = None

    async def poll_once(self, pubsub) -> None:
        message = await pubsub.get_message(
            ignore_subscribe_messages=True,
            timeout=self._normal_interval,
        )
        if message is not None and message.get("channel") == CONFIGURATION_CHANNEL:
            while True:
                duplicate = await pubsub.get_message(
                    ignore_subscribe_messages=True,
                    timeout=0,
                )
                if duplicate is None:
                    break
        await self.refresh()

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        await self.refresh()
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        try:
            while not self._stop_event.is_set():
                try:
                    self._redis = self._redis_factory()
                    self._pubsub = self._redis.pubsub()
                    await self._pubsub.subscribe(CONFIGURATION_CHANNEL)
                    await self.refresh()
                    while not self._stop_event.is_set():
                        await self.poll_once(self._pubsub)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - reconnect through polling
                    logger.error(
                        "System configuration Redis connection failed; using database polling"
                    )
                    await self._close_connection()
                    await self.refresh()
                    with suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(
                            self._stop_event.wait(),
                            timeout=self._disconnected_interval,
                        )
        finally:
            await self._close_connection()

    async def _close_connection(self) -> None:
        pubsub, redis = self._pubsub, self._redis
        self._pubsub, self._redis = None, None
        for resource in (pubsub, redis):
            if resource is None:
                continue
            try:
                close = getattr(resource, "aclose", None) or resource.close
                result = close()
                if result is not None:
                    await result
            except Exception as error:  # noqa: BLE001 - cleanup must continue
                logger.warning(
                    "System configuration Redis cleanup failed: %s",
                    type(error).__name__,
                )

    async def stop(self) -> None:
        self._stop_event.set()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as error:  # noqa: BLE001 - shutdown must continue
                logger.error(
                    "System configuration refresh task stopped with error: %s",
                    type(error).__name__,
                )
        await self._close_connection()


_process_runtime: SystemConfigurationRuntime | None = None
_process_database = None


async def start_system_configuration(run_database) -> SystemConfigurationRuntime:
    """Start the single process-local implementation with a managed DB runner."""
    global _process_runtime
    global _process_database
    if _process_runtime is None:
        from infrastructure.system_configuration.database import configuration_database
        from infrastructure.system_configuration.repository import SystemConfigurationRepository

        _process_database = configuration_database
        repository = SystemConfigurationRepository()

        def load_values():
            with _process_database.session() as session:
                return repository.load_snapshot(session, read_only=True).values

        async def loader():
            return await run_database(load_values)

        _process_runtime = SystemConfigurationRuntime(loader=loader)
    await _process_runtime.start()
    return _process_runtime


async def stop_system_configuration() -> None:
    global _process_runtime
    global _process_database
    runtime, _process_runtime = _process_runtime, None
    if runtime is not None:
        await runtime.stop()
    if _process_database is not None:
        _process_database.dispose()
        _process_database = None


def get_config_snapshot() -> SystemConfigurationSnapshot:
    """Read only the current process memory, never a network dependency."""
    if _process_runtime is None:
        raise ConfigurationNotReadyError("System configuration runtime has not started")
    return _process_runtime.get_snapshot()


def add_configuration_listener(listener: SnapshotListener) -> Callable[[], None]:
    """Subscribe a running process to successful snapshot changes.

    Registration is accepted before the first snapshot is loaded; the listener
    receives that snapshot when the first refresh succeeds.
    """
    if _process_runtime is None:
        raise ConfigurationNotReadyError("System configuration runtime has not started")
    return _process_runtime.add_listener(listener)


def get_configuration_listener_failures() -> dict[str, int]:
    """Return failed configuration listeners and their failure counts."""
    if _process_runtime is None:
        return {}
    return _process_runtime.listener_failures


class ConfigurationListenerSubscription:
    """Manage one listener's subscribe, initial apply and release lifecycle.

    The listener must be synchronous so the initial snapshot can be applied
    without an event loop turn. Applying a snapshot must be idempotent because
    the runtime may retry a failed listener after a later refresh.
    """

    def __init__(self, listener: SnapshotListener) -> None:
        self._listener = listener
        self._unsubscribe: Callable[[], None] | None = None

    @property
    def is_subscribed(self) -> bool:
        return self._unsubscribe is not None

    def subscribe(self) -> bool:
        """Register the listener and apply the loaded snapshot when one exists.

        Returns False while the runtime has not published its first snapshot;
        the registration is kept so the first successful refresh notifies the
        listener. If applying the loaded snapshot fails, the registration is
        released before the error propagates.
        """
        if self._unsubscribe is not None:
            return True
        unsubscribe = add_configuration_listener(self._listener)
        self._unsubscribe = unsubscribe
        try:
            snapshot = get_config_snapshot()
        except ConfigurationNotReadyError:
            return False
        try:
            result = self._listener(None, snapshot)
            if inspect.isawaitable(result):
                if inspect.iscoroutine(result):
                    result.close()
                raise TypeError(
                    "ConfigurationListenerSubscription requires a synchronous listener"
                )
        except Exception:
            self.unsubscribe()
            raise
        return True

    def unsubscribe(self) -> None:
        unsubscribe, self._unsubscribe = self._unsubscribe, None
        if unsubscribe is not None:
            unsubscribe()


def load_system_configuration() -> None:
    """Load one database snapshot without starting Redis for a standalone command."""
    global _process_runtime
    global _process_database
    from infrastructure.system_configuration.database import configuration_database
    from infrastructure.system_configuration.repository import SystemConfigurationRepository

    _process_database = configuration_database
    repository = SystemConfigurationRepository()

    def load_values():
        with _process_database.session() as session:
            return repository.load_snapshot(session, read_only=True).values

    if _process_runtime is None:

        async def loader():
            return load_values()

        _process_runtime = SystemConfigurationRuntime(loader=loader)
    _process_runtime.store_snapshot(load_values())
