"""配置加载与单例缓存

负责 .env 加载、YAML 文件读取、环境变量覆盖以及全局缓存单例.
"""

from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values

from .models import DEFAULT_SEARCH_PROVIDERS, SourceChannelConfig, SouWenConfig
from .template import _DEFAULT_CONFIG_TEMPLATE

logger = logging.getLogger("souwen.config")

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore[assignment]

_RETIRED_AUTH_FIELDS = {
    "api_password": "server.user_password",
    "visitor_password": "server.user_password",
}
_RETIRED_AUTH_ENV_KEYS = {
    "SOUWEN_API_PASSWORD": "SOUWEN_USER_PASSWORD",
    "SOUWEN_VISITOR_PASSWORD": "SOUWEN_USER_PASSWORD",
}
# admin 角色已移除；残留的 SOUWEN_ADMIN_PASSWORD 环境变量不再有消费者，
# 静默忽略以便旧部署（Space Secrets）平滑迁移，而不是让启动失败。
_IGNORED_AUTH_ENV_KEYS = ("SOUWEN_ADMIN_PASSWORD", "SOUWEN_ADMIN_OPEN")
_RETIRED_FEATURE_ENV_KEYS = {
    "SOUWEN_UNPAYWALL_EMAIL": "Unpaywall provider 已退休",
}
_RETIRED_FEATURE_FIELDS = {
    "unpaywall_email": "Unpaywall provider 已退休",
}

_NESTED_CONFIG_FIELDS = frozenset({"sources", "search_defaults"})


def _is_previous_search_template(defaults: object) -> bool:
    """只识别历史模板的整张候选表。单个领域相同也可能是用户的选择。"""
    if not isinstance(defaults, dict):
        return False
    paper = (
        "huggingface crossref openalex datacite zenodo eric pubmed figshare europepmc "
        "hal doaj iacr arxiv openaire osti"
    ).split()
    # 这些模板都包含后来移除的空 images 项，保留它作为识别依据。
    common = {
        "news": ["duckduckgo_news"],
        "patent": [],
        "book": ["library_of_congress", "open_library", "internet_archive"],
        "code": ["stackoverflow", "github"],
        "community": ["juejin", "coolapk"],
        "wiki": ["wikipedia"],
        "images": [],
        "videos": [],
    }
    old_paper = [*paper, "semantic_scholar"]
    return any(
        defaults == {**common, "web": web, "paper": papers}
        for web, papers in (
            (["yahoo"], old_paper),
            (["yahoo", "baidu", "brave"], old_paper),
            (["yahoo", "baidu", "brave"], paper),
        )
    )


def _retired_auth_yaml_keys(raw: dict) -> list[str]:
    """返回 YAML 中已经移除的旧认证字段。"""

    findings: list[str] = []
    for key in _RETIRED_AUTH_FIELDS:
        if key in raw and raw[key] not in (None, ""):
            findings.append(key)
    server = raw.get("server")
    if isinstance(server, dict):
        for key in _RETIRED_AUTH_FIELDS:
            if key in server and server[key] not in (None, ""):
                findings.append(f"server.{key}")
    return findings


def _retired_auth_config_error(keys: list[str]) -> ValueError:
    replacements = ", ".join(f"{key} -> {_RETIRED_AUTH_FIELDS[key.split('.')[-1]]}" for key in keys)
    return ValueError(f"认证配置字段已移除: {replacements}")


def _reject_retired_feature_yaml(raw: dict) -> None:
    findings: list[str] = []
    for key in _RETIRED_FEATURE_FIELDS:
        if key in raw:
            findings.append(key)
    for group, values in raw.items():
        if not isinstance(values, dict):
            continue
        for key in _RETIRED_FEATURE_FIELDS:
            if key in values:
                findings.append(f"{group}.{key}")
    if findings:
        detail = ", ".join(
            f"{key} -> {_RETIRED_FEATURE_FIELDS[key.split('.')[-1]]}" for key in findings
        )
        raise ValueError(f"配置字段已移除: {detail}")


def _reject_retired_auth_env(values: dict[str, str | None]) -> None:
    findings = [
        f"{key} -> {_RETIRED_AUTH_ENV_KEYS[key]}"
        for key in _RETIRED_AUTH_ENV_KEYS
        if values.get(key) not in (None, "")
    ]
    if findings:
        raise ValueError(f"认证环境变量已移除: {', '.join(findings)}")
    retired_features = [
        f"{key} -> {_RETIRED_FEATURE_ENV_KEYS[key]}"
        for key in _RETIRED_FEATURE_ENV_KEYS
        if values.get(key) not in (None, "")
    ]
    if retired_features:
        raise ValueError(f"功能环境变量已移除: {', '.join(retired_features)}")


class ConfigurationError(ValueError):
    """可安全展示给用户的配置错误，不包含原始值或 YAML 片段。"""


def config_path() -> Path:
    """返回当前选中的 YAML 路径。缺省并且没有文件时，返回初始化目标。"""
    if explicit := os.environ.get("SOUWEN_CONFIG_FILE"):
        return Path(explicit).expanduser()
    local = Path("souwen.yaml")
    return local if local.is_file() else Path("~/.config/souwen/config.yaml").expanduser()


def _load_yaml_config(*, strict: bool = False) -> dict:
    """显式选择的文件必须存在且可解析。默认加载仍兼容历史配置。"""
    path = config_path()
    explicit = bool(os.environ.get("SOUWEN_CONFIG_FILE"))
    if not path.is_file():
        if explicit or path.exists():
            raise ConfigurationError("找不到配置文件，请检查 --config 或使用 config init 创建")
        return {}
    if yaml is None:  # pragma: no cover
        raise ConfigurationError("读取配置文件需要 PyYAML，请重新安装 SouWen")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeError, OSError):
        if strict or explicit:
            raise ConfigurationError(
                "无法读取配置，请检查文件权限、UTF-8 编码和 YAML 语法"
            ) from None
        logger.warning("配置 YAML 解析失败，已跳过。请运行 souwen config check")
        return {}
    if not isinstance(raw, dict):
        if strict or explicit:
            raise ConfigurationError("配置顶层应为键值对，请参考 souwen config init 生成的模板")
        return {}
    retired_keys = _retired_auth_yaml_keys(raw)
    if retired_keys:
        raise _retired_auth_config_error(retired_keys)
    _reject_retired_feature_yaml(raw)

    valid_fields = set(SouWenConfig.model_fields)
    flat: dict = {}
    for key, values in raw.items():
        if key in _NESTED_CONFIG_FIELDS or key == "http_backend":
            # 这些字段是嵌套结构，直接传递给 Pydantic 解析。
            flat[key] = values
        elif isinstance(values, dict) and key not in valid_fields:
            # 嵌套分组结构: paper: {openalex_api_key: ...}
            for k, v in values.items():
                if k in valid_fields:
                    flat[k] = v
                elif strict:
                    raise ConfigurationError("配置分组中有未知字段，请对照默认模板检查字段名")
        elif key in valid_fields:
            # 扁平结构: openalex_api_key: ...
            flat[key] = values
        elif strict:
            raise ConfigurationError("配置中有未知字段，请对照默认模板检查字段名")
    if _is_previous_search_template(flat.get("search_defaults")):
        flat["search_defaults"] = dict(DEFAULT_SEARCH_PROVIDERS)
    return flat


_WARP_ENV_ALIASES = {
    "warp_enabled": "WARP_ENABLED",
    "warp_mode": "WARP_MODE",
    "warp_socks_port": "WARP_SOCKS_PORT",
    "warp_endpoint": "WARP_ENDPOINT",
    "warp_bind_address": "WARP_BIND_ADDRESS",
    "warp_startup_timeout": "WARP_STARTUP_TIMEOUT",
    "warp_device_name": "WARP_DEVICE_NAME",
    "warp_proxy_username": "WARP_PROXY_USERNAME",
    "warp_proxy_password": "WARP_PROXY_PASSWORD",
    "warp_usque_path": "WARP_USQUE_PATH",
    "warp_usque_config": "WARP_USQUE_CONFIG",
    "warp_usque_transport": "WARP_USQUE_TRANSPORT",
    "warp_usque_system_dns": "WARP_USQUE_SYSTEM_DNS",
    "warp_usque_on_connect": "WARP_USQUE_ON_CONNECT",
    "warp_usque_on_disconnect": "WARP_USQUE_ON_DISCONNECT",
    "warp_http_port": "WARP_HTTP_PORT",
    "warp_external_proxy": "WARP_EXTERNAL_PROXY",
}


def _coerce_env_value(field_name: str, raw_val: str, env_key: str):
    """按 SouWenConfig 字段类型解析环境变量 / .env 字符串值。"""
    val = raw_val
    field_info = SouWenConfig.model_fields[field_name]
    if field_name in {"dns_servers", "hosts"}:
        if not val.strip():
            return [] if field_name == "dns_servers" else {}
        if field_name == "dns_servers" and not val.lstrip().startswith("["):
            return [item.strip() for item in val.split(",")]
        try:
            parsed = json.loads(val)
        except json.JSONDecodeError:
            raise ConfigurationError(f"请检查 {env_key} 的 JSON 格式") from None
        if not isinstance(parsed, list if field_name == "dns_servers" else dict):
            raise ConfigurationError(f"请检查 {env_key} 的格式")
        return parsed
    if field_info.annotation is bool:
        return val.lower() in ("1", "true", "yes", "on")
    if field_info.annotation in (int, int | None):
        try:
            return int(val)
        except (ValueError, TypeError):
            logger.warning("环境变量 %s 无法转为整数，已忽略", env_key)
            return None
    if field_name in (
        "proxy_pool",
        "cors_origins",
        "trusted_proxies",
        "mcp_allowed_hosts",
        "mcp_allowed_origins",
    ):
        stripped = val.strip()
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                logger.warning("环境变量 %s JSON 解析失败,已忽略", env_key)
                return None
            if not isinstance(parsed, list):
                logger.warning("环境变量 %s 应为 JSON 数组,已忽略", env_key)
                return None
            return [str(p).strip() for p in parsed if str(p).strip()]
        return [p.strip() for p in val.split(",") if p.strip()]
    if field_name == "http_backend" or field_name in _NESTED_CONFIG_FIELDS:
        try:
            parsed = json.loads(val)
        except json.JSONDecodeError:
            logger.warning("环境变量 %s JSON 解析失败,已忽略", env_key)
            return None
        if isinstance(parsed, dict):
            return parsed
        logger.warning("环境变量 %s 应为 JSON 对象,已忽略", env_key)
        return None
    return val


def _load_env_mapping(values: dict[str, str | None], *, strict: bool = False) -> dict:
    """将 .env 或 os.environ 的键值映射为 SouWenConfig kwargs。"""
    _reject_retired_auth_env(values)
    kwargs: dict = {}
    env_prefix = "SOUWEN_"
    for field_name in SouWenConfig.model_fields:
        env_key = f"{env_prefix}{field_name.upper()}"
        val = values.get(env_key)
        alias_key = None
        if val is None and field_name in _WARP_ENV_ALIASES:
            alias_key = _WARP_ENV_ALIASES[field_name]
            val = values.get(alias_key)
        if val is None:
            continue
        source_key = alias_key or env_key
        parsed = _coerce_env_value(field_name, val, source_key)
        if strict and (
            parsed is None
            or (
                SouWenConfig.model_fields[field_name].annotation is bool
                and val.lower() not in {"1", "0", "true", "false", "yes", "no", "on", "off"}
            )
        ):
            raise ConfigurationError(f"请检查环境变量 {source_key} 的格式")
        if parsed is not None:
            kwargs[field_name] = parsed
    return kwargs


def _load_dotenv_config(*, strict: bool = False) -> dict:
    """加载当前目录 .env，优先级低于 YAML，且不污染 os.environ。"""
    path = Path(".env")
    if not path.is_file():
        return {}
    return _load_env_mapping(dotenv_values(path), strict=strict)


_client_config: ContextVar[SouWenConfig | None] = ContextVar("souwen_client_config", default=None)


@contextmanager
def client_config(config: SouWenConfig):
    """只在当前 SDK 调用及其子任务内绑定实例配置，不改进程环境或默认缓存。"""
    token = _client_config.set(config)
    try:
        yield
    finally:
        _client_config.reset(token)


@lru_cache(maxsize=1)
def _cached_config() -> SouWenConfig:
    """缓存合并后的配置，来源优先级为环境变量、YAML、.env、默认值。

    环境变量名为 SOUWEN_<字段名大写>，WARP 同时兼容无前缀写法。
    变更后调用 reload_config() 刷新。
    """
    return load_config()


def get_config() -> SouWenConfig:
    scoped = _client_config.get()
    return scoped if scoped is not None else _cached_config()


get_config.cache_clear = _cached_config.cache_clear
get_config.cache_info = _cached_config.cache_info
get_config.cache_parameters = _cached_config.cache_parameters


def load_config(*, strict: bool = False) -> SouWenConfig:
    """合并同一套配置来源。config check 还检查通常会被忽略的输入错误。"""
    kwargs = _load_dotenv_config(strict=strict)
    kwargs.update(_load_yaml_config(strict=strict))
    kwargs.update(_load_env_mapping(dict(os.environ), strict=strict))
    _drop_removed_domain_defaults(kwargs)
    sources = kwargs.get("sources")
    if strict and isinstance(sources, dict):
        for channel in sources.values():
            if (
                isinstance(channel, dict)
                and channel.keys() - SourceChannelConfig.model_fields.keys()
            ):
                raise ConfigurationError("sources 中存在未知的频道配置字段，请对照模板检查")
    return SouWenConfig(**kwargs)


_REMOVED_SEARCH_DOMAINS = frozenset({"images"})


def _drop_removed_domain_defaults(kwargs: dict) -> None:
    """剥离用户配置里已删除领域的默认候选条目（3.x 领域收敛的迁移语义）。

    仅当条目是空列表时剥离——非空的自定义领域表仍然交给模型校验报错，
    避免悄悄丢掉用户显式写的源候选。
    """

    defaults = kwargs.get("search_defaults")
    if not isinstance(defaults, dict):
        return
    stale = [
        domain
        for domain in _REMOVED_SEARCH_DOMAINS
        if isinstance(defaults.get(domain), (list, tuple)) and not defaults[domain]
    ]
    if not stale:
        return
    migrated = {domain: value for domain, value in defaults.items() if domain not in stale}
    kwargs["search_defaults"] = migrated


def reload_config() -> SouWenConfig:
    """清除缓存并返回重新加载的配置

    清理缓存后重新按 环境变量 > YAML > .env > 默认值 的顺序加载配置。

    Returns:
        新加载的 SouWenConfig 实例
    """
    get_config.cache_clear()
    return get_config()


def ensure_config_file() -> Path | None:
    """若不存在任何配置文件则自动生成一份到 ~/.config/souwen/config.yaml

    检查顺序:./souwen.yaml → ~/.config/souwen/config.yaml
    若都不存在,则创建 ~/.config/souwen/config.yaml(包含默认模板).

    Returns:
        配置文件路径(若成功生成)或 None(文件系统只读或其他错误)

    Note:
        用于初次设置或 Docker 容器首次启动时生成默认配置模板.
    """
    target = config_path()
    if target.is_file():
        return target
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(
            target, "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)
        ) as stream:
            stream.write(_DEFAULT_CONFIG_TEMPLATE)
        return target
    except OSError:
        return None
