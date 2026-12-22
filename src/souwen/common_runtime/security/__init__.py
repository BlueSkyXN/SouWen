"""Security runtime boundary. Owner: Common Runtime. Allowed dependencies: standard library and common runtime."""

import asyncio

from souwen.common_runtime.egress.network import current_network

from . import fetch_target
from .fetch_target import ResolvedFetchTarget
from .redaction import redact_secret_text, redact_secret_url, scrub_secret_text


def resolve_fetch_target(url: str) -> tuple[ResolvedFetchTarget | None, str]:
    network = current_network()
    if not network.enabled:
        return fetch_target.resolve_fetch_target(url)
    preferred = 6 if ":" in (network.egress_ip or "") else 4
    return fetch_target._resolve_fetch_target(url, network.lookup, preferred)


async def resolve_fetch_target_async(url: str) -> tuple[ResolvedFetchTarget | None, str]:
    return await asyncio.to_thread(resolve_fetch_target, url)


def validate_fetch_url(url: str) -> tuple[bool, str]:
    target, reason = resolve_fetch_target(url)
    return target is not None, reason


__all__ = [
    "ResolvedFetchTarget",
    "redact_secret_text",
    "redact_secret_url",
    "resolve_fetch_target",
    "resolve_fetch_target_async",
    "scrub_secret_text",
    "validate_fetch_url",
]
