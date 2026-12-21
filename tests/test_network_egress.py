"""出站网卡、DNS、Hosts 与连接级固定的回归检查，仅使用假解析和本机回环。"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import socket
import struct
from unittest.mock import AsyncMock, Mock

import dns.message
import dns.rrset
import httpx
import pytest
from pydantic import ValidationError

from souwen import cli, config
from souwen.common_runtime.egress import dns_lookup, network
from souwen.common_runtime.egress.httpx_network import network_options
from souwen.common_runtime.egress.network import NetworkOptions, current_network, network_scope
from souwen.common_runtime.provider_support.browser_pinning_proxy import PinnedLoopbackProxy
from souwen.common_runtime.provider_support.scraper.base import BaseScraper
from souwen.common_runtime.security import resolve_fetch_target, resolve_fetch_target_async
from souwen.runtime import build_target_runtime


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for key in tuple(os.environ):
        if key.startswith(("SOUWEN_", "WARP_")):
            monkeypatch.delenv(key)


def test_config_layers_and_ephemeral_cli(monkeypatch, capsys):
    Path(".env").write_text("SOUWEN_INTERFACE=old\nSOUWEN_EGRESS_IP=192.0.2.7\n")
    Path("souwen.yaml").write_text(
        "general:\n  interface: eth0\n  dns_servers: [1.1.1.1]\n  hosts: {Example.ORG.: 8.8.8.8}\n"
    )
    cfg = config.reload_config()
    assert (cfg.interface, cfg.egress_ip) == ("eth0", "192.0.2.7")
    assert cfg.hosts == {"example.org": "8.8.8.8"}
    monkeypatch.setenv("SOUWEN_DNS_SERVERS", "9.9.9.9, 9.9.9.9, ::1")
    monkeypatch.setenv("SOUWEN_HOSTS", '{"bücher.example":"2001:4860:4860::8888"}')
    cfg = config.reload_config()
    assert cfg.dns_servers == ["9.9.9.9", "::1"]
    assert cfg.hosts == {"xn--bcher-kva.example": "2001:4860:4860::8888"}
    assert (
        cli.main(
            [
                "--interface",
                "test net",
                "config",
                "show",
                "--dns-server",
                "8.8.8.8",
                "--egress-ip",
                "10.0.0.4",
                "--hosts",
                "a.example=1.1.1.1",
                "--hosts",
                "b.example=::1",
                "--json",
            ]
        )
        == 0
    )
    text = capsys.readouterr().out
    info = json.loads(text)
    assert info["interface_configured"] and info["egress_ip_configured"]
    assert info["dns_server_count"] == 1 and info["hosts_count"] == 2
    assert not any(raw in text for raw in ("test net", "10.0.0.4", "8.8.8.8", "a.example"))
    assert config.get_config() == cfg
    assert "SOUWEN_EGRESS_IP" not in os.environ


@pytest.mark.parametrize(
    "kwargs",
    [
        {"interface": "bad\0name"},
        {"egress_ip": "0.0.0.0"},
        {"egress_ip": "domain.test"},
        {"dns_servers": ["resolver.test"]},
        {"dns_servers": ["ff02::1"]},
        {"hosts": {"foo.test:80": "1.1.1.1"}},
        {"hosts": {"*.example": "1.1.1.1"}},
        {"hosts": {"ALIAS.": "1.1.1.1", "alias": "8.8.8.8"}},
        {"hosts": {"test": "garbage"}},
    ],
)
def test_bad_network_input_rejected(kwargs):
    with pytest.raises(ValidationError):
        config.SouWenConfig(**kwargs)


def test_bad_cli_and_env_never_revert_to_default_route(monkeypatch, capsys):
    assert cli.main(["config", "check", "--hosts", "missing-address"]) == 2
    monkeypatch.setenv("SOUWEN_DNS_SERVERS", "[malformed")
    assert cli.main(["config", "show", "--json"]) == 2
    monkeypatch.delenv("SOUWEN_DNS_SERVERS")
    monkeypatch.setenv("SOUWEN_HOSTS", "[]")
    assert cli.main(["config", "check"]) == 2
    captured = capsys.readouterr()
    assert "malformed" not in captured.out + captured.err


def test_cli_refuses_missing_interface_without_network(monkeypatch, capsys):
    monkeypatch.setattr(socket, "if_nametoindex", Mock(side_effect=OSError("missing")))
    for command in (["config", "check"], ["search", "example"], ["doctor", "--live"]):
        assert cli.main([*command, "--interface", "not-an-interface", "--json"]) == 2
        output = capsys.readouterr().err
        assert "网卡" in output and "not-an-interface" not in output
    assert "SOUWEN_INTERFACE" not in os.environ


@pytest.mark.parametrize(
    ("platform", "family", "level", "option", "value"),
    [
        ("linux", socket.AF_INET, socket.SOL_SOCKET, 25, b"eth0\0"),
        ("darwin", socket.AF_INET, socket.IPPROTO_IP, 25, struct.pack("=I", 7)),
        ("darwin", socket.AF_INET6, socket.IPPROTO_IPV6, 125, struct.pack("=I", 7)),
        ("win32", socket.AF_INET, socket.IPPROTO_IP, 31, struct.pack("!I", 7)),
        ("win32", socket.AF_INET6, socket.IPPROTO_IPV6, 31, struct.pack("=I", 7)),
    ],
)
def test_platform_binding_before_connect(monkeypatch, platform, family, level, option, value):
    monkeypatch.setattr(network.sys, "platform", platform)
    if platform == "linux":
        monkeypatch.setattr(socket, "SO_BINDTODEVICE", 25, raising=False)
    monkeypatch.setattr(socket, "if_nametoindex", lambda name: 7)
    monkeypatch.setattr(socket, "if_indextoname", lambda index: "eth0")
    sock = Mock(family=family)
    ip = "192.0.2.1" if family == socket.AF_INET else "2001:db8::1"
    NetworkOptions(interface="eth0", egress_ip=ip).bind(sock)
    sock.setsockopt.assert_called_once_with(level, option, value)
    sock.bind.assert_called_once_with((ip, 0))


async def test_interface_failure_never_connects_elsewhere(monkeypatch):
    loop = asyncio.get_running_loop()
    connect = AsyncMock()
    monkeypatch.setattr(loop, "sock_connect", connect)
    monkeypatch.setattr(socket, "if_nametoindex", Mock(side_effect=OSError("missing")))
    with pytest.raises(OSError, match="missing"):
        await NetworkOptions(interface="missing").connect("127.0.0.1", 80)
    connect.assert_not_awaited()


def test_bound_dns_queries_both_families_and_retries_truncation(monkeypatch):
    calls = []

    def reply(q, server, *, sock, **kwargs):
        assert server == "127.0.0.1"
        assert sock.getsockname()[0] == "127.0.0.1"
        kind = q.question[0].rdtype.name
        calls.append((kind, sock.type))
        if kind == "A" and sock.type == socket.SOCK_DGRAM:
            raise dns.message.Truncated()
        answer = dns.message.make_response(q)
        answer.answer.append(
            dns.rrset.from_text(
                "fixture.test.",
                30,
                "IN",
                kind,
                "1.1.1.1" if kind == "A" else "2606:4700:4700::1111",
            )
        )
        return dns.message.from_wire(answer.to_wire())

    # TCP 路径同样检查 socket 绑定，不向本机的 DNS 服务发送数据。
    monkeypatch.setattr(socket.socket, "connect", lambda *args: None)
    monkeypatch.setattr(dns_lookup.dns.query, "udp", reply)
    monkeypatch.setattr(dns_lookup.dns.query, "tcp", reply)
    options = NetworkOptions(egress_ip="127.0.0.1", dns_servers=("127.0.0.1",))
    assert [a[4][0] for a in options.lookup("fixture.test", 80)] == [
        "1.1.1.1",
        "2606:4700:4700::1111",
    ]
    assert calls == [
        ("A", socket.SOCK_DGRAM),
        ("A", socket.SOCK_STREAM),
        ("AAAA", socket.SOCK_DGRAM),
    ]


def test_dns_failure_and_mixed_answers_never_bypass_ssrf(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: pytest.fail("system DNS fallback"))
    with network_scope(NetworkOptions(dns_servers=("1.1.1.1",))):
        monkeypatch.setattr(dns_lookup, "query_addresses", Mock(side_effect=socket.gaierror()))
        assert "DNS" in resolve_fetch_target("https://fixture.test/")[1]
        monkeypatch.setattr(dns_lookup, "query_addresses", lambda *_: ["8.8.8.8", "::1"])
        assert resolve_fetch_target("https://fixture.test/")[0] is None


async def test_hosts_are_scoped_and_checked_before_pinning(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: pytest.fail("network lookup"))
    monkeypatch.setattr(dns_lookup, "query_addresses", lambda *a: pytest.fail("DNS before Hosts"))

    async def lookup(address):
        with network_scope(NetworkOptions(hosts={"site.test": address}, dns_servers=("1.1.1.1",))):
            return await resolve_fetch_target_async("https://site.test:8443/path")

    (a, _), (b, _), (blocked, _) = await asyncio.gather(
        lookup("1.1.1.1"), lookup("2606:4700:4700::1111"), lookup("169.254.169.254")
    )
    assert blocked is None
    assert a.connect_url == "https://1.1.1.1:8443/path"
    assert b.connect_url == "https://[2606:4700:4700::1111]:8443/path"
    assert a.host_header == "site.test:8443" and a.sni_hostname == "site.test"
    assert not current_network().enabled


@pytest.mark.parametrize("use_proxy", [False, True])
async def test_httpx_preserves_host_and_binds_first_hop(monkeypatch, use_proxy):
    seen = []

    async def accept(reader, writer):
        seen.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    async with server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(socket, "getaddrinfo", lambda *a: pytest.fail("unexpected system DNS"))
        host = "proxy.test" if use_proxy else "api.test"
        proxy = f"http://proxy.test:{port}" if use_proxy else None
        net = NetworkOptions(egress_ip="127.0.0.1", hosts={host: "127.0.0.1"})
        async with httpx.AsyncClient(**network_options(net, proxy), trust_env=False) as client:
            response = await client.get(f"http://api.test:{port}/path")
        assert response.text == "ok"
        assert f"Host: api.test:{port}".encode() in seen[0]
        assert seen[0].startswith(b"GET http://api.test:" if use_proxy else b"GET /path ")


@pytest.mark.parametrize("scheme", ["http", "https", "socks5"])
async def test_proxy_cannot_bypass_bound_dialer(monkeypatch, scheme):
    calls = []

    async def reject(self, host, port, socket_options=None):
        calls.append((host, port, self.interface))
        raise OSError("fixture")

    monkeypatch.setattr(NetworkOptions, "connect", reject)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: pytest.fail("unexpected DNS"))
    options = network_options(NetworkOptions(interface="fixture"), f"{scheme}://proxy.test:8080")
    async with httpx.AsyncClient(**options, trust_env=False) as client:
        with pytest.raises(httpx.ConnectError):
            await client.get("https://api.example.org/")
    assert calls == [("proxy.test", 8080, "fixture")]


async def test_pinned_relay_uses_validated_ip_or_proxy_first_hop(monkeypatch):
    dial = AsyncMock(side_effect=OSError("fixture"))
    monkeypatch.setattr(NetworkOptions, "connect", dial)
    with network_scope(NetworkOptions(interface="test0")):
        for proxy, addr in [
            (None, ("1.1.1.1", 443)),
            ("socks5://proxy.test:1080", ("proxy.test", 1080)),
        ]:
            relay = PinnedLoopbackProxy(target_url="https://example.org", upstream_proxy=proxy)
            with pytest.raises(OSError, match="fixture"):
                await relay._open_upstream("1.1.1.1", 443)
            dial.assert_awaited_with(*addr)


async def test_curl_uses_ephemeral_pinned_relay_and_closes_on_error(monkeypatch):
    relay = Mock(start=AsyncMock(), close=AsyncMock(), url="http://127.0.0.1:1")
    monkeypatch.setattr(
        "souwen.common_runtime.provider_support.browser_pinning_proxy.PinnedLoopbackProxy",
        lambda **kw: relay,
    )
    session = Mock(request=AsyncMock(side_effect=OSError("fixture")))
    with network_scope(NetworkOptions(interface="test0")):
        async with BaseScraper(use_curl_cffi=False) as scraper:
            with pytest.raises(OSError, match="fixture"):
                await scraper._curl_request(session, "GET", "https://example.org")
    session.request.assert_awaited_once_with("GET", "https://example.org", proxy=relay.url)
    relay.close.assert_awaited_once()


async def test_separate_runtimes_use_their_own_network(monkeypatch):
    from souwen.server.doctor import _probe_source

    monkeypatch.setenv("SOUWEN_MAX_RETRIES", "1")
    seen = []

    async def fake_connect(self, host, port, socket_options=None):
        seen.append((host, self.interface, current_network().interface))
        raise OSError("fixture")

    monkeypatch.setattr(NetworkOptions, "connect", fake_connect)

    async def query(interface):
        runtime = build_target_runtime(config.SouWenConfig(interface=interface, max_retries=1))
        try:
            await _probe_source(runtime, "crossref", ["test"])
        finally:
            await runtime.close()

    await asyncio.gather(query("a"), query("b"))
    assert sorted(seen) == [("api.crossref.org", "a", "a"), ("api.crossref.org", "b", "b")]
    assert not current_network().enabled
