# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""External Memory provider construction for Management."""

from contracts.constants import environment as consts
from infrastructure.memory.provider import MemoryExternalProviderService as SharedProviderService
from management.db.memory.provider import repository as memory_provider_config_db
from management.services.memory.providers.configuration import MemoryProviderConfigService
from management.services.memory.providers.plugins import PluginLoader

_provider_service: "MemoryExternalProviderService | None" = None


class MemoryExternalProviderService(SharedProviderService):
    def __init__(self, plugin_loader: PluginLoader, config_service: MemoryProviderConfigService):
        super().__init__(plugin_loader, config_service, lambda config_id: memory_provider_config_db.disable_provider_config(config_id))


def get_memory_external_provider_service() -> MemoryExternalProviderService:
    """Return the process-wide external provider service used by Agent runtime."""
    global _provider_service
    if _provider_service is None:
        plugin_loader = PluginLoader(
            consts.MEMORY_PROVIDER_PLUGINS_DIR,
            include_builtin_plugins=True,
        )
        plugin_loader.load_all()
        config_service = MemoryProviderConfigService(plugin_loader)
        _provider_service = MemoryExternalProviderService(
            plugin_loader=plugin_loader,
            config_service=config_service,
        )
    return _provider_service
