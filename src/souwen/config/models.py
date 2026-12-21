"""SouWen 配置数据模型

包含 SourceChannelConfig（单源频道配置）与 SouWenConfig（全局配置）。
"""

from __future__ import annotations

import ipaddress
import logging
import random
import re
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from souwen.modules.search.data.census_order import CENSUS_CANDIDATE_ORDER

from .validators import _validate_proxy_url

logger = logging.getLogger("souwen.config")
SEARCH_DOMAINS = (
    "web",
    "news",
    "paper",
    "patent",
    "book",
    "code",
    "community",
    "wiki",
    "videos",
)
DEFAULT_SEARCH_PROVIDERS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {domain: CENSUS_CANDIDATE_ORDER[domain] for domain in SEARCH_DOMAINS}
)
_PROVIDER_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,127}$")


def _network_ip(value: str) -> str:
    address = ipaddress.ip_address(value.strip())
    if address.is_unspecified or address.is_multicast or "%" in value:
        raise ValueError("请填写具体的 IPv4 或 IPv6 单播地址")
    return str(address)


class SourceChannelConfig(BaseModel):
    """单源配置，仅覆盖该来源声明支持的代理、凭据、后端或请求选项。"""

    enabled: bool = True
    proxy: str = "inherit"
    http_backend: str = "auto"
    base_url: str | None = Field(default=None, repr=False)
    timeout: float | None = Field(default=None, ge=1.0, le=300.0)
    api_key: str | None = Field(default=None, repr=False)
    headers: dict[str, str] = Field(default_factory=dict, repr=False)
    params: dict[str, str | int | float | bool] = Field(default_factory=dict, repr=False)


class SouWenConfig(BaseModel):
    """全局配置及按源覆盖。网络出口由当前运行时统一应用，代理按源解析。"""

    model_config = ConfigDict(hide_input_in_errors=True)

    @model_validator(mode="before")
    @classmethod
    def _reject_retired_fields(cls, data: Any) -> Any:
        """已退休字段不能在直接构造配置时被静默接受。"""
        if isinstance(data, dict):
            retired = set(data) & {
                "api_password",
                "visitor_password",
                "admin_password",
                "guest_enabled",
            }
            if retired:
                replacements = {
                    "api_password": "user_password",
                    "visitor_password": "user_password",
                    "admin_password": "admin 角色已移除；请只使用 user_password",
                    "guest_enabled": "guest 角色已移除；user_password 留空即开放访问",
                }
                detail = ", ".join(f"{key} -> {replacements[key]}" for key in sorted(retired))
                raise ValueError(f"认证配置字段已移除: {detail}")
            retired_features = {
                "llm": "legacy enriched-synthesis 配置已退休",
                "unpaywall_email": "Unpaywall provider 已退休",
            }
            configured_retired_features = set(data) & set(retired_features)
            if configured_retired_features:
                detail = ", ".join(
                    f"{key} -> {retired_features[key]}"
                    for key in sorted(configured_retired_features)
                )
                raise ValueError(f"配置字段已移除: {detail}")
        return data

    # ===== 论文数据源 =====
    openalex_api_key: str | None = None
    # 已弃用兼容字段；当前不发送给 OpenAlex，配额由 api_key 控制。
    openalex_email: str | None = None
    openaire_api_key: str | None = None
    doaj_api_key: str | None = None
    zenodo_access_token: str | None = None
    pubmed_api_key: str | None = None
    # ===== 专利数据源 =====
    patentsview_api_key: str | None = Field(default=None, repr=False)
    uspto_api_key: str | None = None
    epo_consumer_key: str | None = None
    epo_consumer_secret: str | None = None

    # ===== 常规搜索 =====
    # 爬虫引擎 (DuckDuckGo/Yahoo/Brave/Google/Bing) 无需 Key
    # API 引擎需要对应的 Key
    searxng_url: str | None = None  # SearXNG 自建实例 URL
    github_token: str | None = None  # GitHub PAT（可选，提升速率限制）
    stackoverflow_api_key: str | None = None  # StackOverflow API Key（可选，提升配额）
    youtube_api_key: str | None = None  # YouTube Data API v3 Key
    # ===== 通用 =====
    proxy: str | None = None
    proxy_pool: list[str] = []
    interface: str | None = Field(default=None, repr=False)
    egress_ip: str | None = Field(default=None, repr=False)
    dns_servers: list[str] = Field(default_factory=list, repr=False)
    hosts: dict[str, str] = Field(default_factory=dict, repr=False)
    timeout: int = 30
    max_retries: int = 3
    search_provider_timeout: float = Field(default=10.0, ge=1.0, le=60.0)
    # jina_reader 作为抓取最后兜底（第三方免费服务），默认关闭（PRD 4.4）
    jina_fallback_enabled: bool = False
    search_request_budget: float = Field(default=25.0, ge=1.0, le=120.0)
    search_demote_after: int = Field(default=3, ge=1, le=20)
    search_demote_seconds: float = Field(default=600.0, ge=1.0, le=86400.0)
    data_dir: str = "~/.local/share/souwen"
    local_catalog_path: str | None = None
    respect_robots_txt: bool = False  # 是否遵守目标站点 robots.txt（builtin fetcher 使用）

    # ===== HTTP 后端 =====
    # 全局默认 HTTP 后端:auto(自动选择)| curl_cffi | httpx
    default_http_backend: str = "auto"
    # 按源覆盖,例如 {"baidu": "httpx", "arxiv": "curl_cffi"}
    http_backend: dict[str, str] = Field(default_factory=dict)

    # ===== 服务（认证） =====
    user_password: str | None = None  # 用户密码(保护搜索和 /sources)
    # /mcp 允许的 Host 头（精确匹配，或 "host:*" 放行任意端口）。默认为空时
    # 由 server 侧合成 loopback + 平台主机（SPACE_HOST）；显式配置则完全取代默认。
    mcp_allowed_hosts: list[str] = Field(default_factory=list)
    # /mcp 允许的 Origin（精确匹配或通配端口）。Origin 缺失的请求不受限（标准
    # Agent 客户端不带 Origin）；带值则必须在列表内。
    mcp_allowed_origins: list[str] = Field(default_factory=list)

    @property
    def effective_user_password(self) -> str | None:
        """解析生效的用户密码；空字符串表示显式开放用户端点。"""
        if self.user_password is not None:
            return self.user_password or None
        return None

    cors_origins: list[str] = Field(
        default_factory=list,
        description="CORS 允许的来源列表,为空时不启用 CORS",
    )
    trusted_proxies: list[str] = Field(
        default_factory=list,
        description=(
            "受信反向代理的 IP/CIDR 列表;只有来自这些地址的请求才会"
            "读取 X-Forwarded-For 头解析真实客户端 IP."
        ),
    )
    expose_docs: bool = Field(
        default=True,
        description="是否暴露 /docs、/redoc、/openapi.json;生产环境可设为 false.",
    )

    # ===== WARP 代理 =====
    warp_enabled: bool = False
    warp_mode: str = "auto"  # auto | wireproxy | usque | external
    warp_socks_port: int = 1080
    warp_endpoint: str | None = None
    warp_bind_address: str = "127.0.0.1"  # 代理绑定地址
    warp_startup_timeout: int = 15  # 启动健康检查超时(秒)
    warp_device_name: str | None = None  # 注册设备名
    warp_proxy_username: str | None = None  # 代理认证用户名
    warp_proxy_password: str | None = None  # 代理认证密码
    # usque 模式
    warp_usque_path: str | None = None  # usque 二进制路径（默认从 PATH 查找）
    warp_usque_config: str | None = None  # usque config.json 路径
    warp_usque_transport: str = "auto"  # auto | quic | http2
    warp_usque_system_dns: bool = False  # 使用系统 DNS 而非隧道 DNS
    warp_usque_on_connect: str | None = None  # 连接后执行的脚本路径
    warp_usque_on_disconnect: str | None = None  # 断开后执行的脚本路径
    warp_http_port: int = 0  # HTTP 代理端口（usque 模式，0=不启用）
    warp_license_key: str | None = None  # WARP+ License Key
    warp_team_token: str | None = None  # ZeroTrust Team Token (JWT)
    warp_gost_args: str | None = None  # 自定义 GOST 启动参数
    # external 模式
    warp_external_proxy: str | None = None  # 外部 WARP 代理地址，如 socks5://warp:1080

    # ===== 数据源频道配置 =====
    sources: dict[str, SourceChannelConfig] = Field(default_factory=dict)

    # ===== Search domain/capability 有序默认表 =====
    search_defaults: dict[str, tuple[str, ...]] = Field(
        default_factory=lambda: dict(DEFAULT_SEARCH_PROVIDERS)
    )

    @field_validator("search_defaults", mode="before")
    @classmethod
    def _validate_search_defaults(cls, value: Any) -> dict[str, tuple[str, ...]]:
        if not isinstance(value, dict):
            raise ValueError("search_defaults must be an object")
        observed = set(value)
        expected = set(SEARCH_DOMAINS)
        if observed != expected:
            missing = ",".join(sorted(expected - observed)) or "none"
            extra = ",".join(sorted(observed - expected)) or "none"
            raise ValueError(
                "search_defaults must exactly cover canonical domains "
                f"(missing={missing}; extra={extra})"
            )
        normalized: dict[str, tuple[str, ...]] = {}
        for domain in SEARCH_DOMAINS:
            providers = value[domain]
            if not isinstance(providers, (list, tuple)):
                raise ValueError(f"search_defaults.{domain} must be a list")
            provider_ids = tuple(
                provider.strip() if isinstance(provider, str) else "" for provider in providers
            )
            invalid = next(
                (
                    provider
                    for provider in provider_ids
                    if not _PROVIDER_ID_PATTERN.fullmatch(provider)
                ),
                None,
            )
            if invalid is not None:
                raise ValueError(f"search_defaults.{domain} has invalid provider ID")
            if len(provider_ids) != len(set(provider_ids)):
                raise ValueError(f"search_defaults.{domain} provider IDs must be unique")
            if domain == "paper" and "semantic_scholar" in provider_ids:
                logger.warning("已跳过停用的 semantic_scholar，请从 search_defaults.paper 移除该项")
                provider_ids = tuple(p for p in provider_ids if p != "semantic_scholar")
            normalized[domain] = provider_ids
        return normalized

    @field_validator("interface")
    @classmethod
    def _check_interface(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        if not value.isprintable():
            raise ValueError("interface 应为本机网卡名或接口索引")
        return value.strip()

    @field_validator("egress_ip")
    @classmethod
    def _check_egress_ip(cls, value: str | None) -> str | None:
        return _network_ip(value) if value and value.strip() else None

    @field_validator("dns_servers")
    @classmethod
    def _check_dns_servers(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(_network_ip(value) for value in values))

    @field_validator("hosts")
    @classmethod
    def _check_hosts(cls, values: dict[str, str]) -> dict[str, str]:
        normalized = {}
        for raw, value in values.items():
            host = raw.strip().removesuffix(".").encode("idna").decode("ascii").lower()
            if (
                len(host) > 253
                or re.fullmatch(r"[0-9.]+", host)
                or any(
                    not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                    for part in host.split(".")
                )
                or host in normalized
            ):
                raise ValueError("hosts 应使用互不重复的完整域名，不含协议、端口或通配符")
            normalized[host] = _network_ip(value)
        return normalized

    @field_validator("proxy")
    @classmethod
    def _check_proxy(cls, v: str | None) -> str | None:
        # 仅校验显式 URL;空/None 放行
        return _validate_proxy_url(v)

    @field_validator("proxy_pool")
    @classmethod
    def _check_proxy_pool(cls, v: list[str]) -> list[str]:
        return [p for p in (_validate_proxy_url(u) for u in (v or [])) if p]

    @property
    def data_path(self) -> Path:
        """返回展开后的数据目录路径"""
        return Path(self.data_dir).expanduser()

    @property
    def local_catalog_db_path(self) -> Path:
        """Return the dedicated local-catalog database path, never the OAuth cache."""
        if self.local_catalog_path:
            return Path(self.local_catalog_path).expanduser()
        return self.data_path / "local_catalog.sqlite3"

    def get_proxy(self) -> str | None:
        """优先从代理池随机选择，否则使用单一代理。"""
        if self.proxy_pool:
            return random.choice(self.proxy_pool)
        return self.proxy

    def get_http_backend(self, source: str) -> Literal["auto", "curl_cffi", "httpx"]:
        """依次读取按源设置和全局默认值，无效时回退到自动检测。"""
        _VALID: set[str] = {"auto", "curl_cffi", "httpx"}
        val = self.http_backend.get(source, self.default_http_backend)
        if val not in _VALID:
            logger.warning("无效的 http_backend 值 %r(源=%s),回退到 auto", val, source)
            return "auto"
        return val  # type: ignore[return-value]

    # ── 数据源频道配置解析 ──────────────────────────────────

    def get_source_config(self, name: str) -> SourceChannelConfig:
        """获取指定源的频道配置,不存在则返回默认值"""
        return self.sources.get(name, SourceChannelConfig())

    def is_source_enabled(self, name: str, *, default: bool = True) -> bool:
        """解析 source 启用状态；未显式配置时使用 registry 提供的默认值。"""
        source_config = self.sources.get(name)
        if source_config is None or "enabled" not in source_config.model_fields_set:
            return default
        return source_config.enabled

    def resolve_proxy(self, source: str) -> str | None:
        """按源选择继承全局、禁用代理、WARP 或显式代理地址。"""
        sc = self.get_source_config(source)
        mode = sc.proxy.strip().lower()
        if mode == "inherit":
            return self.get_proxy()
        if mode == "none":
            return None
        if mode == "warp":
            return f"socks5://localhost:{self.warp_socks_port}"
        # 显式 proxy URL — 校验后返回
        return _validate_proxy_url(sc.proxy)

    def resolve_backend(self, source: str) -> Literal["auto", "curl_cffi", "httpx"]:
        """频道设置优先于旧版按源配置和全局默认值。"""
        _VALID: set[str] = {"auto", "curl_cffi", "httpx"}
        sc = self.get_source_config(source)
        if sc.http_backend != "auto":
            if sc.http_backend in _VALID:
                return sc.http_backend  # type: ignore[return-value]
            logger.warning("无效的 sources.%s.http_backend=%r,回退到 auto", source, sc.http_backend)
        # 回退到旧版 per-source dict → 全局默认
        return self.get_http_backend(source)

    def resolve_api_key(self, source: str, legacy_field: str | None = None) -> str | None:
        """解析 API Key:频道配置 > 旧版 flat key

        Args:
            source: 数据源名称
            legacy_field: 旧版 SouWenConfig 字段名(如 "uspto_api_key")
        """
        sc = self.get_source_config(source)
        if sc.api_key:
            return sc.api_key
        if legacy_field:
            return getattr(self, legacy_field, None)
        return None

    def resolve_base_url(self, source: str, default: str = "") -> str:
        """解析基础 URL:频道覆盖 > 默认值"""
        sc = self.get_source_config(source)
        return sc.base_url or default

    def resolve_headers(self, source: str) -> dict[str, str]:
        """获取频道自定义请求头"""
        return dict(self.get_source_config(source).headers)

    def resolve_params(self, source: str) -> dict[str, str | int | float | bool]:
        """获取频道自定义参数"""
        return dict(self.get_source_config(source).params)
