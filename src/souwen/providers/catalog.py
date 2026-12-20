"""Deterministic discovery of built-in Provider v2 manifests."""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterator, Mapping
from functools import cache
from types import MappingProxyType, ModuleType

from souwen.platform.manifest_registry import ManifestRegistry, ProviderManifest


_PROVIDER_NAMESPACES = (
    "souwen.providers.information_sources",
    "souwen.providers.fetch_sources",
)


def _provider_packages(namespace: str) -> Iterator[str]:
    package = importlib.import_module(namespace)
    for module in sorted(pkgutil.iter_modules(package.__path__), key=lambda item: item.name):
        if module.ispkg:
            yield f"{namespace}.{module.name}"


@cache
def source_modules() -> Mapping[str, ModuleType]:
    """每个进程只发现一次源声明。配置、凭据、健康度和客户端均由各运行时持有。"""
    modules: dict[str, ModuleType] = {}
    for namespace in _PROVIDER_NAMESPACES:
        for package in _provider_packages(namespace):
            module = importlib.import_module(f"{package}.source")
            if not all(
                hasattr(module, name) for name in ("MANIFEST", "PROVIDER_TYPE", "build_provider")
            ):
                raise RuntimeError(f"incomplete provider source module: {package}")
            provider_id = module.MANIFEST.id
            if provider_id in modules:
                raise RuntimeError(f"duplicate provider id: {provider_id}")
            modules[provider_id] = module
    if not modules:
        raise RuntimeError("no provider source modules discovered")
    return MappingProxyType(modules)


def builtin_provider_manifests() -> tuple[ProviderManifest, ...]:
    """Validate the declarations shared by the documentation and runtime."""
    manifests = tuple(module.MANIFEST for module in source_modules().values())
    registry = ManifestRegistry()
    registrations = registry.discover(manifests)
    if any(not registration.accepted for registration in registrations):
        raise RuntimeError("built-in provider manifests contain duplicate package or adapter IDs")
    return tuple(sorted(registry.packages, key=lambda manifest: manifest.id))


def register_manifest_egress_bounds(
    manifests: tuple[ProviderManifest, ...] | None = None,
) -> None:
    """Publish every manifest's declared min/max_egress to the egress module.

    SPEC 5.2：源的阶梯边界由 manifest 声明。common_runtime 不能反向 import
    providers（架构门禁 DEP-004），因此由本模块把声明推进注册表。
    """

    from souwen.common_runtime.egress import EgressBounds, register_egress_bounds
    from souwen.common_runtime.egress.levels import EgressLevel

    levels = {level.label: level for level in EgressLevel}
    for manifest in manifests if manifests is not None else builtin_provider_manifests():
        network = getattr(manifest, "network", None)
        min_name = getattr(network, "min_egress", None)
        max_name = getattr(network, "max_egress", None)
        if min_name is None or max_name is None:
            continue
        register_egress_bounds(
            manifest.id,
            EgressBounds(min_level=levels[min_name], max_level=levels[max_name]),
        )


__all__ = ["builtin_provider_manifests", "register_manifest_egress_bounds", "source_modules"]
