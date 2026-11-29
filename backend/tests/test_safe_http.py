"""Outbound calls to admin-typed addresses never reach internal services (SSRF)."""

import socket

import httpx
import pytest
from pydantic import ValidationError

from app import safe_http
from app.safe_http import BlockedAddress, PublicOnlyTransport, public_address
from app.schemas.app import AppPatch


def _fake_dns(monkeypatch, answers: list[str]) -> None:
    async def fake_getaddrinfo(self, host, port, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in answers]

    monkeypatch.setattr(
        "asyncio.base_events.BaseEventLoop.getaddrinfo", fake_getaddrinfo, raising=True
    )


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "100.64.0.1", "::1", "[::ffff:127.0.0.1]", "0.0.0.0"]
)
async def test_literal_private_addresses_are_refused(host: str) -> None:
    with pytest.raises(BlockedAddress):
        await public_address(host, 443)


async def test_a_name_with_any_private_answer_is_refused(monkeypatch) -> None:
    _fake_dns(monkeypatch, ["93.184.215.14", "169.254.169.254"])
    with pytest.raises(BlockedAddress):
        await public_address("rebind.example", 443)


async def test_connects_to_the_checked_address_and_keeps_the_name(monkeypatch) -> None:
    _fake_dns(monkeypatch, ["93.184.215.14"])
    seen: dict = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["host"] = request.url.host
        seen["header"] = request.headers["host"]
        seen["sni"] = request.extensions.get("sni_hostname")
        return httpx.Response(204)

    transport = PublicOnlyTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=transport) as client:
        response = await client.post("https://hooks.example.com/x", content=b"{}")
    assert response.status_code == 204
    assert seen == {"host": "93.184.215.14", "header": "hooks.example.com", "sni": "hooks.example.com"}


async def test_rebinding_between_check_and_send_is_refused(monkeypatch) -> None:
    _fake_dns(monkeypatch, ["127.0.0.1"])
    called = False

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200)

    transport = PublicOnlyTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(httpx.HTTPError):
            await client.post("https://hooks.example.com/x", content=b"{}")
    assert called is False


def test_client_never_follows_redirects() -> None:
    assert safe_http.public_client().follow_redirects is False


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/logout",
        "https://169.254.169.254/latest/meta-data",
        "https://localhost/logout",
        "https://grafana.internal/logout",
        "https://[::1]/logout",
    ],
)
def test_backchannel_logout_url_must_be_public(url: str) -> None:
    with pytest.raises(ValidationError):
        AppPatch(backchannel_logout_uri=url)


def test_backchannel_logout_url_public_is_fine() -> None:
    assert AppPatch(backchannel_logout_uri="https://grafana.example.com/logout").backchannel_logout_uri
