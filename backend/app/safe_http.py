"""Outbound requests to addresses an admin typed in (webhooks, sign-out connectors,
back-channel logout) may only reach the public internet.

Checking the name once and then letting httpx look it up again leaves a gap: a DNS
name with a short lifetime can answer with a public address for the check and
127.0.0.1 or a cloud metadata address for the real connection ("DNS rebinding").
``PublicOnlyTransport`` closes it by resolving the name itself, refusing anything
that is not a public address, and connecting to exactly that address. TLS still
checks the certificate against the original name (``sni_hostname``).
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket

import httpx


class BlockedAddress(httpx.ConnectError):
    """The name resolved to a private, loopback, link-local or otherwise non-public address."""


async def public_address(host: str, port: int) -> str:
    """One public IP address for ``host``. Raises BlockedAddress if any answer is not public."""
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None:
        if not literal.is_global:
            raise BlockedAddress("address_not_public")
        return str(literal)
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise httpx.ConnectError("dns_failed") from exc
    addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
    if not addresses:
        raise httpx.ConnectError("dns_failed")
    # One bad answer is enough to refuse: the next lookup could pick it.
    if any(not ip.is_global for ip in addresses):
        raise BlockedAddress("address_not_public")
    return str(addresses[0])


class PublicOnlyTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport | None = None) -> None:
        self._inner = inner or httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        port = request.url.port or (443 if request.url.scheme == "https" else 80)
        ip = await public_address(host, port)
        request.url = request.url.copy_with(host=ip)
        request.extensions = {**request.extensions, "sni_hostname": host}
        # The Host header was set from the original URL when the request was built.
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def public_client(**kwargs) -> httpx.AsyncClient:
    """An httpx client that only connects to public addresses and never follows redirects."""
    kwargs.setdefault("follow_redirects", False)
    kwargs.setdefault("transport", PublicOnlyTransport())
    return httpx.AsyncClient(**kwargs)
