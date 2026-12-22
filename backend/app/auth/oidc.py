from collections.abc import Mapping
from typing import Any

from authlib.integrations.starlette_client import OAuth

from app.config import Settings

GOOGLE_METADATA_URL = "https://accounts.google.com/.well-known/openid-configuration"

# Shared Entra addresses, which serve every directory from one metadata document.
ENTRA_SHARED = frozenset({"common", "organizations"})

PROVIDERS = frozenset({"google", "microsoft"})


def entra_metadata_url(tenant: str) -> str:
    return (
        f"https://login.microsoftonline.com/{tenant}/v2.0/"
        ".well-known/openid-configuration"
    )


def entra_issuer(tid: str) -> str:
    return f"https://login.microsoftonline.com/{tid}/v2.0"


def _entra_metadata_issuer(tenant: str) -> dict[str, str]:
    """The issuer Authlib must expect in the metadata, when it is not in the address.

    The shared addresses name the placeholder ``{tenantid}`` as their issuer. Authlib
    1.10 refuses metadata whose issuer does not match the address unless told so here.
    """
    return {"issuer": entra_issuer("{tenantid}")} if tenant in ENTRA_SHARED else {}


def _issued_by_own_directory(claims: Mapping[str, Any], issuer: str) -> bool:
    return bool(claims.get("tid")) and issuer == entra_issuer(claims["tid"])


def microsoft_claims_options(client_id: str) -> dict[str, dict[str, Any]]:
    """What to check in a Microsoft ID token.

    Its issuer names the person's own directory, never the ``{tenantid}`` placeholder
    from the metadata, so it is checked against the token's own ``tid``.
    """
    return {
        "iss": {"essential": True, "validate": _issued_by_own_directory},
        "aud": {"essential": True, "value": client_id},
        "exp": {"essential": True},
    }


def create_oauth(settings: Settings) -> OAuth:
    oauth = OAuth()
    if settings.google_client_id and settings.google_client_secret:
        oauth.register(
            name="google",
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret,
            server_metadata_url=GOOGLE_METADATA_URL,
            client_kwargs={"scope": "openid email profile"},
        )
    if settings.entra_client_id and settings.entra_client_secret:
        oauth.register(
            name="microsoft",
            client_id=settings.entra_client_id,
            client_secret=settings.entra_client_secret,
            server_metadata_url=entra_metadata_url(settings.entra_tenant_id),
            client_kwargs={"scope": "openid email profile"},
            **_entra_metadata_issuer(settings.entra_tenant_id),
        )
    return oauth
