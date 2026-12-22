"""The whole sign-in round trip through Authlib, with the provider's answers faked.

The metadata is shaped like the real one. Microsoft's shared address names the
placeholder ``{tenantid}`` as its issuer, while its tokens name the person's directory.
"""

import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from authlib.integrations.base_client.errors import OAuthError
from joserfc import jwt
from joserfc.jwk import RSAKey
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.auth.oidc import create_oauth, microsoft_claims_options
from app.config import Settings

CLIENT_ID = "client-1"
DIRECTORY = "11111111-2222-3333-4444-555555555555"
OTHER = "99999999-2222-3333-4444-555555555555"
MICROSOFT = "https://login.microsoftonline.com"
KEY = RSAKey.generate_key(2048, {"kid": "k1"})


def _app(provider: str, metadata_issuer: str, claims: dict, *, tenant: str = "common"):
    """A tiny app that signs in the way app/api/auth.py does."""
    oauth = create_oauth(
        Settings(
            google_client_id=CLIENT_ID,
            google_client_secret="s",
            entra_client_id=CLIENT_ID,
            entra_client_secret="s",
            entra_tenant_id=tenant,
        )
    )
    client = getattr(oauth, provider)
    nonce: dict[str, str] = {}

    def answer(request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/.well-known/openid-configuration"):
            body = {
                "issuer": metadata_issuer,
                "authorization_endpoint": "https://idp.test/authorize",
                "token_endpoint": "https://idp.test/token",
                "jwks_uri": "https://idp.test/keys",
                "id_token_signing_alg_values_supported": ["RS256"],
            }
        elif path == "/keys":
            body = {"keys": [KEY.as_dict(private=False, use="sig", alg="RS256")]}
        else:
            now = int(time.time())
            token = {"aud": CLIENT_ID, "sub": "s1", "iat": now, "exp": now + 600, **nonce, **claims}
            body = {
                "access_token": "at",
                "token_type": "Bearer",
                "id_token": jwt.encode({"alg": "RS256", "kid": "k1"}, token, KEY),
            }
        return httpx.Response(200, json=body)

    client.client_kwargs["transport"] = httpx.MockTransport(answer)

    async def login(request):
        response = await client.authorize_redirect(request, "http://app.test/callback")
        query = parse_qs(urlsplit(response.headers["location"]).query)
        nonce["nonce"] = query["nonce"][0]
        return response

    async def callback(request):
        options = (
            {"claims_options": microsoft_claims_options(CLIENT_ID)}
            if provider == "microsoft"
            else {}
        )
        try:
            token = await client.authorize_access_token(request, **options)
        except OAuthError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return JSONResponse(dict(token["userinfo"]))

    return Starlette(
        routes=[Route("/login", login), Route("/callback", callback)],
        middleware=[Middleware(SessionMiddleware, secret_key="x")],
    )


async def _sign_in(app) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://app.test"
    ) as browser:
        start = await browser.get("/login")
        assert start.status_code == 302
        state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
        return await browser.get("/callback", params={"code": "c", "state": state})


@pytest.mark.parametrize("tenant", ["common", "organizations"])
async def test_microsoft_sign_in_through_a_shared_address(tenant: str) -> None:
    claims = {"iss": f"{MICROSOFT}/{DIRECTORY}/v2.0", "tid": DIRECTORY}
    app = _app("microsoft", f"{MICROSOFT}/{{tenantid}}/v2.0", claims, tenant=tenant)
    response = await _sign_in(app)
    assert response.status_code == 200, response.text
    assert response.json()["tid"] == DIRECTORY


async def test_microsoft_sign_in_through_one_directory() -> None:
    claims = {"iss": f"{MICROSOFT}/{DIRECTORY}/v2.0", "tid": DIRECTORY}
    app = _app("microsoft", f"{MICROSOFT}/{DIRECTORY}/v2.0", claims, tenant=DIRECTORY)
    assert (await _sign_in(app)).status_code == 200


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": f"{MICROSOFT}/{OTHER}/v2.0", "tid": DIRECTORY},
        {"iss": f"{MICROSOFT}/{DIRECTORY}/v2.0"},
        {"tid": DIRECTORY},
        {"iss": f"https://evil.test/{DIRECTORY}/v2.0", "tid": DIRECTORY},
    ],
    ids=["another directory", "no tid", "no issuer", "another host"],
)
async def test_microsoft_token_from_the_wrong_issuer_is_refused(claims: dict) -> None:
    app = _app("microsoft", f"{MICROSOFT}/{{tenantid}}/v2.0", claims)
    assert (await _sign_in(app)).status_code == 400


async def test_google_sign_in() -> None:
    claims = {"iss": "https://accounts.google.com"}
    app = _app("google", "https://accounts.google.com", claims)
    assert (await _sign_in(app)).status_code == 200
