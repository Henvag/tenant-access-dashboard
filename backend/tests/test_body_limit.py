"""Big bodies are refused before an endpoint reads them; rate-limit memory stays bounded."""

from httpx import ASGITransport, AsyncClient

from app import main
from app.body_limit import MAX_BODY_BYTES
from app.rate_limit import SlidingWindowLimiter


async def test_declared_large_body_is_refused() -> None:
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://t") as http:
        response = await http.post("/oauth/register", content=b"x" * (MAX_BODY_BYTES + 1))
    assert response.status_code == 413


async def test_streamed_large_body_is_refused() -> None:
    async def chunks():
        for _ in range(MAX_BODY_BYTES // 65536 + 2):
            yield b"x" * 65536

    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://t") as http:
        response = await http.post("/billing/webhook", content=chunks())
    assert response.status_code == 413


async def test_normal_bodies_pass() -> None:
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://t") as http:
        response = await http.post("/oauth/register", json={"redirect_uris": "nope"})
    assert response.status_code == 400


def test_limiter_forgets_quiet_addresses() -> None:
    limiter = SlidingWindowLimiter(limit=5, window_seconds=0.0, max_keys=100)
    for i in range(1000):
        limiter.allow(f"ip-{i}")
    assert len(limiter._hits) <= 101
