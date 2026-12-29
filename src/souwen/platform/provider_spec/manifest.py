"""按来源声明生成同一套 Provider 元数据。调用与权限仍取决于各源的 SPEC。"""

from typing import Literal

from souwen.platform.manifest_registry import ProviderManifest


def provider_manifest(
    provider_id: str,
    export: str,
    hosts: list[str],
    *,
    capability: Literal["search", "fetch"] = "search",
    adapter_id: str | None = None,
    target_egress: str = "none",
    required_secrets: tuple[str, ...] = (),
    enabled_by_default: bool = True,
    max_egress: str = "impersonate",
    optional_secrets: list[str] | None = None,
    config_keys: tuple[str, ...] = (),
    suffix: str = "",
    availability: str = "configured",
    proxy_supported: bool = False,
) -> ProviderManifest:
    """只提取公共约定，来源名称、凭据、可用条件和网络范围由各包声明。"""
    schema = f"{provider_id.replace('_', '-')}{suffix}-provider-config-v1"
    return ProviderManifest.model_validate(
        {
            "schema_version": 2,
            "id": provider_id,
            "version": "2.0.0rc6",
            "contract_version": "provider-v2",
            "capabilities": [capability],
            "enabled_by_default": enabled_by_default,
            "adapters": [
                {
                    "id": adapter_id or f"{provider_id}-{capability}",
                    "capability": capability,
                    "export": export,
                    "availability": availability,
                }
            ],
            "configuration": {
                "schema_reference": schema,
                "unknown_key_policy": "reject",
                "non_secret_keys": ["enabled", *config_keys],
            },
            "secrets": {
                "references": required_secrets,
                "optional_references": optional_secrets or [],
            },
            "network": {
                "egress_hosts": hosts,
                "target_egress": target_egress,
                "min_egress": "impersonate",
                "max_egress": max_egress,
                "proxy_supported": proxy_supported or max_egress in {"proxy", "browser"},
                "browser_required": max_egress == "browser",
            },
            "risk": {"authenticated": bool(required_secrets), "costed": False},
            "observability": {"dimensions": ["provider", "adapter", "capability", "outcome"]},
            "compatibility": {
                "contract_versions": ["provider-v2"],
                "config_schema_versions": [schema],
            },
        }
    )
