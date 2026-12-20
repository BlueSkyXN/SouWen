"""兼容旧的运行时导入路径，新代码使用 souwen.runtime。"""

from souwen.runtime import (
    ProviderCatalogItem,
    ReadinessSnapshot,
    RuntimeMetadata,
    TargetDeliveryServices,
    TargetRuntime,
    _build_search_selector,
    _discover_source_modules,
    build_target_runtime,
    search_domains_by_provider,
    search_source_hosts,
)

__all__ = [
    "ProviderCatalogItem",
    "ReadinessSnapshot",
    "RuntimeMetadata",
    "TargetDeliveryServices",
    "TargetRuntime",
    "_build_search_selector",
    "_discover_source_modules",
    "build_target_runtime",
    "search_domains_by_provider",
    "search_source_hosts",
]
