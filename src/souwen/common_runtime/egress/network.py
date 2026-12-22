"""出站连接策略。只绑定本次连接的套接字，不改系统路由或全局解析器。"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import struct
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class NetworkOptions:
    interface: str | None = None
    egress_ip: str | None = None
    dns_servers: tuple[str, ...] = ()
    hosts: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_config(cls, config):
        fields = vars(config)
        return cls(
            fields.get("interface"),
            fields.get("egress_ip"),
            tuple(fields.get("dns_servers", ())),
            dict(fields.get("hosts", {})),
        )

    @property
    def enabled(self) -> bool:
        return bool(self.interface or self.egress_ip or self.dns_servers or self.hosts)

    def bind(self, sock: socket.socket) -> None:
        """先限定路由接口，再绑定源地址。任何一步失败都不能换回默认线路。"""
        if self.interface:
            _bind_interface(sock, self.interface)
        if self.egress_ip:
            if _family(self.egress_ip) != sock.family:
                raise OSError("源 IP 与目标的地址族不匹配")
            sock.bind((self.egress_ip, 0))

    def check_binding(self) -> None:
        """在发请求前检查本机绑定能力，不向外发送数据。"""
        if not self.interface and not self.egress_ip:
            return
        family = _family(self.egress_ip or "")
        if (
            self.egress_ip
            and self.dns_servers
            and all(_family(server) != family for server in self.dns_servers)
        ):
            raise OSError("DNS 服务器与源 IP 的地址族不匹配")
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            self.bind(sock)

    def lookup(self, host: str, port: int | None, family=socket.AF_UNSPEC, kind=socket.SOCK_STREAM):
        """保留 getaddrinfo 的结果形状，交由调用者校验完整地址集。"""
        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            name = host.rstrip(".").encode("idna").decode("ascii").lower()
            if name in self.hosts:
                addresses = [self.hosts[name]]
            elif self.dns_servers:
                from .dns_lookup import query_addresses

                addresses = query_addresses(name, self)
            else:
                return socket.getaddrinfo(host, port, family, kind)
        else:
            addresses = [str(addr)]
        return [(_family(ip), kind, socket.IPPROTO_TCP, "", (ip, port or 0)) for ip in addresses]

    async def connect(self, host: str, port: int, socket_options=()) -> socket.socket:
        """连接已解析的 IP。域名只用于原请求的 Host 和 TLS SNI。"""
        infos = await asyncio.to_thread(self.lookup, host, port)
        failure: OSError | None = None
        for family, _, _, _, address in infos:
            if self.egress_ip and family != _family(self.egress_ip):
                continue
            sock = socket.socket(family, socket.SOCK_STREAM)
            try:
                self.bind(sock)
                for option in socket_options or ():
                    sock.setsockopt(*option)
                sock.setblocking(False)
                await asyncio.get_running_loop().sock_connect(sock, (address[0], port))
                return sock
            except OSError as exc:
                sock.close()
                failure = exc
            except BaseException:
                sock.close()
                raise
        raise failure or OSError("没有与源 IP 匹配的目标地址")


def _family(ip: str) -> int:
    return socket.AF_INET6 if ":" in ip else socket.AF_INET


def _interface_index(name: str) -> int:
    if name.isdecimal():
        index = int(name)
        if not 0 < index <= 0xFFFFFFFF:
            raise OSError("网卡索引无效")
        socket.if_indextoname(index)
        return index
    try:
        return socket.if_nametoindex(name)
    except OSError:
        if sys.platform != "win32":
            raise
    # Windows 的 if_nametoindex 接受系统名。用户界面通常显示的是接口别名。
    import ctypes

    luid = ctypes.c_uint64()
    index = ctypes.c_uint32()
    api = ctypes.windll.iphlpapi
    if api.ConvertInterfaceAliasToLuid(ctypes.c_wchar_p(name), ctypes.byref(luid)) or (
        api.ConvertInterfaceLuidToIndex(ctypes.byref(luid), ctypes.byref(index))
    ):
        raise OSError("找不到指定网卡")
    return index.value


def _bind_interface(sock: socket.socket, name: str) -> None:
    index = _interface_index(name)
    v6 = sock.family == socket.AF_INET6
    level = socket.IPPROTO_IPV6 if v6 else socket.IPPROTO_IP
    if sys.platform.startswith("linux"):
        device = socket.if_indextoname(index).encode() + b"\0"
        sock.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_BINDTODEVICE", 25), device)
    elif sys.platform == "darwin":
        # Darwin 的 IP_BOUND_IF / IPV6_BOUND_IF 常量并非所有 Python 版本都导出。
        sock.setsockopt(level, 125 if v6 else 25, struct.pack("=I", index))
    elif sys.platform == "win32":
        # Winsock 的 IP_UNICAST_IF 使用网络字节序，IPV6_UNICAST_IF 使用主机字节序。
        sock.setsockopt(level, 31, struct.pack("=I" if v6 else "!I", index))
    else:
        raise OSError("当前平台不支持指定出站网卡")


_active: ContextVar[NetworkOptions | None] = ContextVar("souwen_network", default=None)


def current_network(config=None) -> NetworkOptions:
    network = _active.get()
    if network is not None:
        return network
    if config is None:
        from souwen.config import get_config

        config = get_config()
    return NetworkOptions.from_config(config)


@contextmanager
def network_scope(network: NetworkOptions):
    token = _active.set(network)
    try:
        yield
    finally:
        _active.reset(token)
