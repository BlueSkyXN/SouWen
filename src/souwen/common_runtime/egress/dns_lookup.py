"""自定义 DNS 复用出站套接字绑定，报文校验、CNAME 解析和重试由 dnspython 负责。"""

from __future__ import annotations

import socket

import dns.exception
import dns.nameserver
import dns.query
import dns.resolver

from .network import NetworkOptions, _family


class _BoundNameServer(dns.nameserver.Do53Nameserver):
    def __init__(self, address: str, network: NetworkOptions):
        super().__init__(address)
        self.network = network

    def query(self, request, timeout, source, source_port, max_size, **kwargs):
        kind = socket.SOCK_STREAM if max_size else socket.SOCK_DGRAM
        with socket.socket(_family(self.address), kind) as sock:
            self.network.bind(sock)
            if max_size:
                # UDP 截断后仍用指定网卡和服务器进行 TCP 重试。
                sock.settimeout(timeout)
                sock.connect((self.address, self.port))
                sock.setblocking(False)
                return dns.query.tcp(request, self.address, timeout=timeout, sock=sock, **kwargs)
            sock.setblocking(False)
            return dns.query.udp(
                request,
                self.address,
                timeout=timeout,
                sock=sock,
                raise_on_truncation=True,
                ignore_unexpected=True,
                ignore_errors=True,
                **kwargs,
            )


def query_addresses(host: str, network: NetworkOptions) -> list[str]:
    resolver = dns.resolver.Resolver(configure=False)
    resolver.nameservers = [_BoundNameServer(ip, network) for ip in network.dns_servers]
    resolver.timeout = 1.5
    resolver.lifetime = 4
    addresses = []
    for kind in ("A", "AAAA"):
        try:
            answer = resolver.resolve(host, kind, search=False, raise_on_no_answer=False)
        except dns.resolver.NXDOMAIN:
            break
        except dns.exception.DNSException:
            continue
        addresses.extend(record.address for record in answer)
    if not addresses:
        raise socket.gaierror("指定的 DNS 未返回可用地址")
    return addresses
