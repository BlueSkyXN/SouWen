"""HTTPX 的网络出口适配。HTTP、CONNECT 与 SOCKS 连接共用同一套绑定逻辑。"""

from __future__ import annotations

import anyio
import httpcore
import httpx
from httpcore._backends.anyio import AnyIOStream

from .network import NetworkOptions


class _BoundBackend(httpcore.AnyIOBackend):
    def __init__(self, network: NetworkOptions):
        self.network = network

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        try:
            with anyio.fail_after(timeout):
                sock = await self.network.connect(host, port, socket_options)
                try:
                    return AnyIOStream(await anyio.abc.SocketStream.from_socket(sock))
                except BaseException:
                    sock.close()
                    raise
        except TimeoutError as exc:
            raise httpcore.ConnectTimeout("指定出口连接超时") from exc
        except (OSError, anyio.BrokenResourceError) as exc:
            raise httpcore.ConnectError("指定出口连接失败，请检查网卡、源 IP 和解析设置") from exc


def network_transport(
    network: NetworkOptions, proxy: str | None, *, limits: httpx.Limits | None = None
) -> httpx.AsyncHTTPTransport | None:
    if not network.enabled:
        return None
    transport = httpx.AsyncHTTPTransport(
        proxy=proxy, trust_env=False, limits=limits or httpx.Limits()
    )
    # HTTPX 没有公开 network_backend 参数。保留它创建的 TLS、认证和代理池，
    # 仅在首次建连前替换拨号器。上游结构变化时拒绝使用未绑定的默认出口。
    pool = transport._pool
    if not hasattr(pool, "_network_backend"):
        raise RuntimeError("当前 HTTPX 连接池不支持指定网络出口")
    pool._network_backend = _BoundBackend(network)
    return transport


def network_options(network: NetworkOptions, proxy: str | None = None, **kwargs) -> dict:
    transport = network_transport(network, proxy, **kwargs)
    # AsyncClient(proxy=...) 会另建一个 transport，覆盖显式绑定的连接池。
    return {"transport": transport, "proxy": None} if transport else {"proxy": proxy}
