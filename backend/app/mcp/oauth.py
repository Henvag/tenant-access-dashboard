"""OAuth for the MCP server, so claude.ai connectors and ChatGPT/Codex plugins can connect
by signing in instead of pasting a token.

Follows the MCP authorization spec (2025-11-25):
  1. A request to /mcp without a valid token gets 401 with a ``resource_metadata``
     link to the protected resource metadata (RFC 9728).
  2. That names this site as the authorization server; its metadata (RFC 8414) lists
     the endpoints below.
  3. The client registers itself at /oauth/register (RFC 7591).
  4. It sends the browser to /oauth/authorize with PKCE (S256, required). The person
     signs in with Google or Microsoft as usual, must be an admin, and picks read only
     or read and write on a consent page. The company is the one they are signed in to.
  5. /oauth/token swaps the code for an access token (1 hour) and a refresh token.
     Refreshing rotates both and keeps the connection alive for 90 days from last use.

A connection is an ``ai_tool_tokens`` row, so it shows under AI tools, can be revoked
there, and ends when its owner is deactivated, exactly like a pasted token. Access
tokens, refresh tokens and codes all start with their tenant's id, so the server can
scope row-level security before it looks up their hash.
"""

from __future__ import annotations

import html
import re
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.ai_tools.tokens import (
    CODE_PREFIX,
    MAX_TOKENS,
    REFRESH_PREFIX,
    connection_of,
    hash_token,
    new_refresh_token,
    new_token,
    tenant_of,
    token_hint,
    token_state,
)
from app.auth.audit import record_admin_event
from app.auth.rls import set_tenant_rls
from app.auth.session import read_login_session
from app.config import settings
from app.db import get_db
from app.demo import is_demo_tenant
from app.models import AiToolToken, AuditEventType, McpAuthCode, McpClient, Tenant, User, UserRole
from app.oauth.pending import PENDING_AUTHORIZE_KEY, PENDING_SAML_KEY
from app.oauth.service import hash_secret, pkce_matches, verify_secret
from app.rate_limit import SlidingWindowLimiter
from app.http_client import client_ip
from app.security_headers import csp_hash

router = APIRouter(tags=["mcp-oauth"])

CLIENT_PREFIX = "mcp_"
SCOPE_READ = "workspace:read"
SCOPE_WRITE = "workspace:write"
SCOPES = (SCOPE_READ, SCOPE_WRITE)
ACCESS_TTL = timedelta(hours=1)
# A connection lives this long after it was last refreshed.
GRANT_TTL = timedelta(days=90)
CODE_TTL = timedelta(minutes=5)
# A used refresh token that comes back later than this ends the connection.
REUSE_LEEWAY = timedelta(minutes=1)
CONSENT_KEY = "mcp_consent"
MAX_REDIRECT_URIS = 5

register_limiter = SlidingWindowLimiter(limit=20, window_seconds=3600)

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def issuer() -> str:
    return settings.public_origin.rstrip("/")


def resource_url() -> str:
    return f"{issuer()}/mcp"


def resource_metadata_url() -> str:
    return f"{issuer()}/.well-known/oauth-protected-resource/mcp"


def is_mcp_client_id(client_id: str | None) -> bool:
    return bool(client_id) and client_id.startswith(CLIENT_PREFIX)


def www_authenticate(error: str | None = None) -> str:
    parts = [f'resource_metadata="{resource_metadata_url()}"', f'scope="{SCOPE_READ}"']
    if error:
        parts.insert(0, f'error="{error}"')
    return "Bearer " + ", ".join(parts)


# ---------- discovery ----------


def protected_resource_metadata() -> dict:
    return {
        "resource": resource_url(),
        "authorization_servers": [issuer()],
        "scopes_supported": list(SCOPES),
        "bearer_methods_supported": ["header"],
        "resource_name": "Tenant Access",
        "resource_documentation": "https://github.com/Henvag/tenant-access-dashboard/blob/main/docs/mcp.md",
    }


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
async def oauth_protected_resource() -> dict:
    return protected_resource_metadata()


def authorization_server_metadata() -> dict:
    base = issuer()
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "jwks_uri": f"{base}/.well-known/jwks.json",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": [
            "none",
            "client_secret_post",
            "client_secret_basic",
        ],
        "scopes_supported": ["openid", "email", "profile", *SCOPES],
        "authorization_response_iss_parameter_supported": True,
    }


@router.get("/.well-known/oauth-authorization-server")
async def oauth_authorization_server() -> dict:
    return authorization_server_metadata()


@router.get("/.well-known/openai-apps-challenge")
async def openai_apps_challenge() -> PlainTextResponse:
    """The OpenAI plugin directory's domain check: the exact token, nothing else."""
    token = settings.openai_apps_challenge.strip()
    if not token:
        return PlainTextResponse("Not found", status_code=status.HTTP_404_NOT_FOUND)
    return PlainTextResponse(token)


# ---------- dynamic client registration (RFC 7591) ----------


def _registration_error(description: str, error: str = "invalid_client_metadata") -> JSONResponse:
    return JSONResponse(
        {"error": error, "error_description": description}, status_code=400, headers=_NO_STORE
    )


LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")

# Where the AI tools we know send people back to: Claude's and OpenAI's documented callback
# addresses, and Cursor's. Anyone can register a client called "Claude"; only these
# addresses show it really is. A tool that isn't here still works, with a warning.
# A path ending in "/" is followed by one id.
KNOWN_REDIRECTS = (
    ("claude.ai", "/api/mcp/auth_callback"),
    ("claude.com", "/api/mcp/auth_callback"),
    ("chatgpt.com", "/connector_platform_oauth_redirect"),
    ("chatgpt.com", "/connector/oauth/"),
    ("www.cursor.com", "/agents/mcp/oauth/callback"),
)
_CALLBACK_ID = re.compile(r"[A-Za-z0-9_-]+")


def redirect_kind(uri: str) -> str:
    """``known``, ``local`` (an app on the person's own computer) or ``unknown``."""
    parts = urlsplit(uri)
    if parts.hostname in LOCAL_HOSTS:
        return "local"
    if parts.scheme == "https" and parts.port in (None, 443) and not parts.query:
        for host, path in KNOWN_REDIRECTS:
            if parts.hostname != host:
                continue
            if not path.endswith("/"):
                if parts.path == path:
                    return "known"
            elif parts.path.startswith(path) and _CALLBACK_ID.fullmatch(parts.path[len(path) :]):
                return "known"
    return "unknown"


def shown_name(client_name: str, redirect_uri: str) -> str:
    """What to call a client on our own pages. An unknown one goes by its address, since
    the name is whatever it typed when it registered."""
    if redirect_kind(redirect_uri) == "unknown":
        return urlsplit(redirect_uri).hostname or "?"
    return client_name


def _connection_name(client_name: str, redirect_uri: str) -> str:
    """The name under AI tools and in the audit log. Leads with the address if unknown."""
    shown = shown_name(client_name, redirect_uri)
    return shown if shown == client_name else f"{shown} ({client_name})"[:80]


def valid_redirect_uri(uri: str) -> bool:
    """HTTPS anywhere, or plain HTTP back to this computer (Claude Code, Codex CLI).

    Browsers and Python read some odd addresses differently: ``https://evil.example\\@claude.ai``
    is claude.ai to Python and evil.example to a browser. The consent page shows the host, so
    anything that could be read two ways is refused.
    """
    if not isinstance(uri, str) or len(uri) > 2048 or "#" in uri:
        return False
    if not uri.isascii() or not uri.isprintable() or " " in uri or "\\" in uri:
        return False
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    if not parts.hostname or "@" in parts.netloc or "%" in parts.netloc:
        return False
    if not uri.lower().startswith(("https://", "http://")):
        return False
    try:
        parts.port
    except ValueError:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and parts.hostname in LOCAL_HOSTS


def _clean_name(value: object) -> str:
    if not isinstance(value, str):
        return "AI tool"
    cleaned = "".join(ch for ch in value if ch.isprintable()).strip()
    return cleaned[:80] or "AI tool"


@router.post("/oauth/register")
async def register_client(request: Request, db: AsyncSession = Depends(get_db)):
    if not register_limiter.allow(f"register:{client_ip(request) or 'unknown'}"):
        return JSONResponse({"error": "rate_limited"}, status_code=429, headers=_NO_STORE)
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        return _registration_error("body must be JSON")
    if not isinstance(body, dict):
        return _registration_error("body must be a JSON object")

    uris = body.get("redirect_uris")
    if not isinstance(uris, list) or not 1 <= len(uris) <= MAX_REDIRECT_URIS:
        return _registration_error(
            f"redirect_uris must list 1 to {MAX_REDIRECT_URIS} addresses", "invalid_redirect_uri"
        )
    if not all(valid_redirect_uri(uri) for uri in uris):
        return _registration_error(
            "redirect_uris must use https, or http to localhost", "invalid_redirect_uri"
        )
    grant_types = body.get("grant_types") or ["authorization_code", "refresh_token"]
    if not isinstance(grant_types, list) or not all(
        grant in ("authorization_code", "refresh_token") for grant in grant_types
    ):
        return _registration_error("grant_types may be authorization_code and refresh_token")
    response_types = body.get("response_types") or ["code"]
    if response_types != ["code"]:
        return _registration_error("response_types must be code")
    method = body.get("token_endpoint_auth_method") or "none"
    if method not in ("none", "client_secret_post", "client_secret_basic"):
        return _registration_error("unsupported token_endpoint_auth_method")

    client_id = f"{CLIENT_PREFIX}{secrets.token_urlsafe(24)}"
    secret = secrets.token_urlsafe(40) if method != "none" else None
    row = McpClient(
        client_id=client_id,
        client_name=_clean_name(body.get("client_name")),
        redirect_uris=list(uris),
        secret_hash=hash_secret(secret) if secret else None,
    )
    db.add(row)
    await db.commit()

    out = {
        "client_id": client_id,
        "client_id_issued_at": int(datetime.now(UTC).timestamp()),
        "client_name": row.client_name,
        "redirect_uris": row.redirect_uris,
        "grant_types": grant_types,
        "response_types": ["code"],
        "token_endpoint_auth_method": method,
        "scope": " ".join(SCOPES),
    }
    if secret:
        out["client_secret"] = secret
        out["client_secret_expires_at"] = 0
    return JSONResponse(out, status_code=status.HTTP_201_CREATED, headers=_NO_STORE)


# ---------- authorize + consent ----------


def _lang(request: Request) -> str:
    accept = (request.headers.get("accept-language") or "").lower()
    first = accept.split(",")[0].strip()
    return "no" if first.startswith(("nb", "nn", "no")) else "en"


TEXT = {
    "en": {
        "title": "Connect {client} to Tenant Access",
        "lead": "{client} wants to use {company} as you ({email}).",
        "redirect": "After you choose, you go back to {host}.",
        "started": "Only continue if you just started this yourself in {client}. If someone sent you the link, press Cancel.",
        "local": "This goes back to an app on this computer. If the next page doesn't load, don't send its address to anyone: it contains the key to your company.",
        "unknown_title": "We don't know {host}",
        "unknown_body": "It calls itself “{name}”, but anyone can pick any name. If you allow it, {host} can read your company's people, apps and audit log.",
        "unknown_confirm": "I started this myself and I trust {host}",
        "unknown_missing": "Tick the box to say you trust {host}, or press Cancel.",
        "read": "Read only",
        "read_hint": "List people and apps, and read the audit log.",
        "write": "Read and write",
        "write_hint": "Also deactivate people everywhere. {client} should ask you first.",
        "after": "Everything it does goes in the audit log. You can revoke it any time under AI tools.",
        "allow": "Allow",
        "cancel": "Cancel",
        "admins_only": "Only admins can connect AI tools. Ask an admin in {company}.",
        "demo": "The demo company can't connect AI tools. Sign in with your own company to try it.",
        "limit": "{company} already has 10 AI tools connected. Revoke one under AI tools first.",
        "bad_request": "This sign-in link is not valid: {reason}. Start again from {client}.",
        "error_title": "Can't connect",
        "back": "Back to Tenant Access",
    },
    "no": {
        "title": "Koble {client} til Tenant Access",
        "lead": "{client} vil bruke {company} som deg ({email}).",
        "redirect": "Når du har valgt, går du tilbake til {host}.",
        "started": "Fortsett bare hvis du nettopp startet dette selv i {client}. Fikk du lenken av noen andre, trykk Avbryt.",
        "local": "Dette går tilbake til en app på denne maskinen. Hvis neste side ikke laster, må du ikke sende adressen til noen: den inneholder nøkkelen til selskapet ditt.",
        "unknown_title": "Vi kjenner ikke {host}",
        "unknown_body": "Den kaller seg «{name}», men hvem som helst kan velge hvilket som helst navn. Hvis du tillater den, kan {host} lese personene, appene og revisjonsloggen til selskapet ditt.",
        "unknown_confirm": "Jeg startet dette selv og stoler på {host}",
        "unknown_missing": "Kryss av for at du stoler på {host}, eller trykk Avbryt.",
        "read": "Bare lese",
        "read_hint": "Liste personer og apper, og lese revisjonsloggen.",
        "write": "Lese og skrive",
        "write_hint": "Også deaktivere personer overalt. {client} bør spørre deg først.",
        "after": "Alt den gjør, står i revisjonsloggen. Du kan trekke tilbake tilgangen når som helst under KI-verktøy.",
        "allow": "Tillat",
        "cancel": "Avbryt",
        "admins_only": "Bare administratorer kan koble til KI-verktøy. Spør en administrator i {company}.",
        "demo": "Demoselskapet kan ikke koble til KI-verktøy. Logg inn med ditt eget selskap for å prøve.",
        "limit": "{company} har allerede 10 KI-verktøy koblet til. Trekk tilbake ett under KI-verktøy først.",
        "bad_request": "Denne innloggingslenken er ikke gyldig: {reason}. Start på nytt fra {client}.",
        "error_title": "Kan ikke koble til",
        "back": "Tilbake til Tenant Access",
    },
}

_PAGE_STYLE = """
body{margin:0;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:#f4f6f5;color:#14201d}
main{max-width:440px;margin:8vh auto;padding:28px;background:#fff;border:1px solid #dde4e1;border-radius:10px}
.brand{display:flex;align-items:center;gap:10px;font-weight:600;margin-bottom:20px}
h1{font-size:1.2rem;margin:0 0 12px}
p{line-height:1.5;margin:0 0 12px}
.muted{color:#52605c;font-size:.9rem}
label.choice{display:block;border:1px solid #dde4e1;border-radius:8px;padding:12px;margin:10px 0;cursor:pointer}
label.choice:has(input:checked){border-color:#0a6455;background:#eef7f5}
label.choice span{display:block;color:#52605c;font-size:.9rem;margin-left:24px}
.actions{display:flex;gap:10px;margin-top:18px}
button{font:inherit;padding:9px 18px;border-radius:7px;border:1px solid #c9d3cf;background:#fff;cursor:pointer}
button.primary{background:#0a6455;border-color:#0a6455;color:#fff}
a{color:#0a6455}
.warn{border:1px solid #e3b5b0;background:#fdf3f2;border-radius:8px;padding:12px 14px;margin:0 0 14px}
.warn strong{display:block;margin-bottom:4px;color:#b42318;overflow-wrap:anywhere}
.warn p{margin:0;font-size:.9rem;overflow-wrap:anywhere}
label.confirm{display:flex;gap:8px;align-items:baseline;margin:14px 0 0;font-size:.95rem;overflow-wrap:anywhere}
h1,p{overflow-wrap:anywhere}
"""


# The T-key mark, same drawing as frontend/src/BrandMark.tsx.
_MARK = (
    '<svg width="28" height="28" viewBox="0 0 256 256" aria-hidden="true">'
    '<rect width="256" height="256" rx="72" fill="#0a6455"/>'
    '<path fill-rule="evenodd" fill="#e8f5f0" d="M71.84 60.92H184.16A12.48 12.48 0 0 1 196.64 73.40V92.12'
    "A12.48 12.48 0 0 1 184.16 104.60H143.60V160.76H171.68V176.36H159.20V195.08H112.40V104.60H71.84"
    "A12.48 12.48 0 0 1 59.36 92.12V73.40A12.48 12.48 0 0 1 71.84 60.92ZM128 74.18A8.58 8.58 0 1 0 128 91.34"
    'A8.58 8.58 0 1 0 128 74.18Z"/></svg>'
)


_PAGE_HEADERS = {
    **_NO_STORE,
    # Our own scripts are allowed only because Cloudflare hides the email address in the
    # page and adds /cdn-cgi/scripts/.../email-decode.min.js to show it again.
    # No form-action: browsers apply it to the redirect back to the AI tool as well.
    "Content-Security-Policy": (
        f"default-src 'none'; script-src 'self'; style-src {csp_hash(_PAGE_STYLE)}; "
        "base-uri 'none'; frame-ancestors 'none'"
    ),
}


def _page(lang: str, title: str, body: str, status_code: int = 200) -> HTMLResponse:
    doc = f"""<!doctype html>
<html lang="{'nb' if lang == 'no' else 'en'}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{html.escape(title)}</title><style>{_PAGE_STYLE}</style></head>
<body><main><div class="brand">{_MARK}Tenant Access</div>{body}</main></body></html>"""
    return HTMLResponse(doc, status_code=status_code, headers=_PAGE_HEADERS)


def _error_page(lang: str, message: str, status_code: int = 400) -> HTMLResponse:
    t = TEXT[lang]
    body = (
        f"<h1>{html.escape(t['error_title'])}</h1><p>{html.escape(message)}</p>"
        f'<p><a href="{html.escape(issuer())}/">{html.escape(t["back"])}</a></p>'
    )
    return _page(lang, t["error_title"], body, status_code)


def _redirect_back(redirect_uri: str, params: dict[str, str]) -> RedirectResponse:
    params = {**params, "iss": issuer()}
    joiner = "&" if urlsplit(redirect_uri).query else "?"
    return RedirectResponse(f"{redirect_uri}{joiner}{urlencode(params)}", status_code=302)


def _resource_ok(resource: str | None) -> bool:
    if not resource:
        return True
    return resource.rstrip("/") in (resource_url(), issuer())


async def authorize(request: Request, db: AsyncSession) -> HTMLResponse | RedirectResponse:
    """/oauth/authorize for an MCP client. Called by app.api.oauth.authorize."""
    lang = _lang(request)
    t = TEXT[lang]
    q = request.query_params
    client = await db.get(McpClient, q.get("client_id", ""))
    redirect_uri = q.get("redirect_uri", "")
    if client is None:
        return _error_page(lang, t["bad_request"].format(reason="unknown client", client="the AI tool"))
    # Checked again here: clients registered before a rule was added must follow it too.
    if redirect_uri not in client.redirect_uris or not valid_redirect_uri(redirect_uri):
        # Never redirect to an address the client did not register.
        return _error_page(
            lang, t["bad_request"].format(reason="unknown redirect_uri", client=client.client_name)
        )
    state = q.get("state")
    base = {"state": state} if state else {}
    if q.get("response_type") != "code":
        return _redirect_back(redirect_uri, {**base, "error": "unsupported_response_type"})
    challenge = q.get("code_challenge", "")
    if q.get("code_challenge_method") != "S256" or not 43 <= len(challenge) <= 128:
        return _redirect_back(
            redirect_uri,
            {**base, "error": "invalid_request", "error_description": "PKCE with S256 is required"},
        )
    if not _resource_ok(q.get("resource")):
        return _redirect_back(redirect_uri, {**base, "error": "invalid_target"})
    requested = set((q.get("scope") or SCOPE_READ).split())
    kind = redirect_kind(redirect_uri)
    name = shown_name(client.client_name, redirect_uri)

    identities = await read_login_session(db, request.session)
    if identities is None:
        request.session.pop(PENDING_SAML_KEY, None)
        request.session[PENDING_AUTHORIZE_KEY] = str(request.url.query)
        location = f"{issuer()}/?{urlencode({'continue': name})}"
        return RedirectResponse(location, status_code=302)
    request.session.pop(PENDING_AUTHORIZE_KEY, None)

    user_id, tenant_id = identities
    await set_tenant_rls(db, tenant_id)
    user = await db.scalar(
        select(User).where(User.id == user_id, User.tenant_id == tenant_id).options(
            selectinload(User.tenant)
        )
    )
    if user is None or user.disabled_at is not None:
        request.session.clear()
        request.session[PENDING_AUTHORIZE_KEY] = str(request.url.query)
        return RedirectResponse(
            f"{issuer()}/?{urlencode({'continue': name})}", status_code=302
        )
    company = user.tenant.name if user.tenant else ""
    if is_demo_tenant(tenant_id):
        return _error_page(lang, t["demo"], 403)
    if user.role != UserRole.admin:
        return _error_page(lang, t["admins_only"].format(company=company), 403)

    nonce = secrets.token_urlsafe(24)
    request.session[CONSENT_KEY] = {
        "nonce": nonce,
        "client_id": client.client_id,
        "redirect_uri": redirect_uri,
        "state": state or "",
        "code_challenge": challenge,
        "tenant_id": str(tenant_id),
        "user_id": str(user.id),
    }
    host = urlsplit(redirect_uri).hostname or redirect_uri
    # An unknown tool never starts on read and write.
    write_checked = " checked" if SCOPE_WRITE in requested and kind != "unknown" else ""
    read_checked = "" if write_checked else " checked"
    e = html.escape
    warning = notice = confirm = ""
    if kind == "unknown":
        warning = (
            f"<div class=\"warn\" role=\"note\"><strong>{e(t['unknown_title'].format(host=host))}</strong>"
            f"<p>{e(t['unknown_body'].format(host=host, name=client.client_name))}</p></div>"
        )
        confirm = (
            '<label class="confirm"><input type="checkbox" name="trusted" value="yes" required> '
            f"<span>{e(t['unknown_confirm'].format(host=host))}</span></label>"
        )
    else:
        notice = f"<p class=\"muted\">{e(t['started'].format(client=name))}</p>"
        if kind == "local":
            notice += f"<p class=\"muted\">{e(t['local'])}</p>"
    allow_class = "" if kind == "unknown" else ' class="primary"'
    body = f"""
<h1>{e(t['title'].format(client=name))}</h1>
{warning}<p>{e(t['lead'].format(client=name, company=company, email=user.email))}</p>
<form method="post" action="/oauth/mcp/consent">
<input type="hidden" name="nonce" value="{e(nonce)}">
<label class="choice"><input type="radio" name="access" value="read"{read_checked}> <strong>{e(t['read'])}</strong>
<span>{e(t['read_hint'])}</span></label>
<label class="choice"><input type="radio" name="access" value="write"{write_checked}> <strong>{e(t['write'])}</strong>
<span>{e(t['write_hint'].format(client=name))}</span></label>
<p class="muted">{e(t['after'])}</p>
<p class="muted">{e(t['redirect'].format(host=host))}</p>
{notice}
{confirm}<div class="actions"><button{allow_class} type="submit" name="decision" value="allow">{e(t['allow'])}</button>
<button type="submit" name="decision" value="cancel" formnovalidate>{e(t['cancel'])}</button></div>
</form>"""
    return _page(lang, t["title"].format(client=name), body)


@router.post("/oauth/mcp/consent")
async def consent(
    request: Request,
    db: AsyncSession = Depends(get_db),
    nonce: str = Form(""),
    access: str = Form("read"),
    decision: str = Form("cancel"),
    trusted: str = Form(""),
):
    lang = _lang(request)
    t = TEXT[lang]
    pending = request.session.pop(CONSENT_KEY, None)
    if not pending or not secrets.compare_digest(str(pending.get("nonce", "")), nonce):
        return _error_page(lang, t["bad_request"].format(reason="expired", client="the AI tool"))
    redirect_uri = pending["redirect_uri"]
    base = {"state": pending["state"]} if pending.get("state") else {}
    if decision != "allow":
        return _redirect_back(redirect_uri, {**base, "error": "access_denied"})

    if redirect_kind(redirect_uri) == "unknown" and trusted != "yes":
        host = urlsplit(redirect_uri).hostname or ""
        return _error_page(lang, t["unknown_missing"].format(host=host))

    identities = await read_login_session(db, request.session)
    if identities is None or str(identities[0]) != pending["user_id"] or str(
        identities[1]
    ) != pending["tenant_id"]:
        return _error_page(lang, t["bad_request"].format(reason="signed out", client="the AI tool"))
    user_id, tenant_id = identities
    await set_tenant_rls(db, tenant_id)
    user = await db.scalar(select(User).where(User.id == user_id, User.tenant_id == tenant_id))
    client = await db.get(McpClient, pending["client_id"])
    if user is None or client is None or user.disabled_at is not None or user.role != UserRole.admin:
        return _error_page(lang, t["bad_request"].format(reason="not allowed", client="the AI tool"))

    active = await db.scalar(
        select(func.count())
        .select_from(AiToolToken)
        .where(
            AiToolToken.tenant_id == tenant_id,
            AiToolToken.revoked_at.is_(None),
            AiToolToken.expires_at > datetime.now(UTC),
            # Reconnecting the same tool replaces its old connection, so it doesn't count.
            (AiToolToken.client_id.is_(None)) | (AiToolToken.client_id != client.client_id)
            | (AiToolToken.user_id != user.id),
        )
    )
    if (active or 0) >= MAX_TOKENS:
        tenant = await db.get(Tenant, tenant_id)
        return _error_page(lang, t["limit"].format(company=tenant.name if tenant else ""))

    raw = new_token(tenant_id, CODE_PREFIX)
    db.add(
        McpAuthCode(
            code_hash=hash_token(raw),
            tenant_id=tenant_id,
            user_id=user.id,
            client_id=client.client_id,
            redirect_uri=redirect_uri,
            code_challenge=pending["code_challenge"],
            can_write=access == "write",
            expires_at=datetime.now(UTC) + CODE_TTL,
        )
    )
    await db.execute(
        delete(McpAuthCode).where(
            McpAuthCode.tenant_id == tenant_id, McpAuthCode.expires_at < datetime.now(UTC)
        )
    )
    await db.commit()
    return _redirect_back(redirect_uri, {**base, "code": raw})


# ---------- token ----------


def _token_error(error: str, description: str, http_status: int = 400) -> JSONResponse:
    headers = dict(_NO_STORE)
    if http_status == 401:
        headers["WWW-Authenticate"] = 'Basic realm="tenant-access"'
    return JSONResponse(
        {"error": error, "error_description": description}, status_code=http_status, headers=headers
    )


def _token_response(access: str, refresh: str, can_write: bool) -> JSONResponse:
    scope = f"{SCOPE_READ} {SCOPE_WRITE}" if can_write else SCOPE_READ
    return JSONResponse(
        {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": int(ACCESS_TTL.total_seconds()),
            "refresh_token": refresh,
            "scope": scope,
        },
        headers=_NO_STORE,
    )


async def _owner_ok(db: AsyncSession, user_id, tenant_id) -> User | None:
    user = await db.scalar(select(User).where(User.id == user_id, User.tenant_id == tenant_id))
    if user is None or user.disabled_at is not None or user.role != UserRole.admin:
        return None
    return user


async def _end_if_reused(
    db: AsyncSession,
    request: Request,
    client: McpClient,
    tenant_id: UUID,
    refresh_token: str,
    now: datetime,
) -> None:
    """End the connection when a refresh token that was already used comes back.

    Each one works once, so two parties hold copies and one of them may have stolen it.
    We can't tell which, so both lose access and the admin connects again (RFC 9700,
    4.14.2). A repeat within a minute is a tool that asked twice, and is only refused.
    """
    connection_id = connection_of(refresh_token)
    if connection_id is None:
        return
    grant = await db.scalar(
        select(AiToolToken)
        .where(
            AiToolToken.id == connection_id,
            AiToolToken.tenant_id == tenant_id,
            AiToolToken.client_id == client.client_id,
        )
        .options(selectinload(AiToolToken.user))
        .with_for_update()
    )
    if grant is None or token_state(grant, now) != "active" or grant.access_expires_at is None:
        return
    if now - (grant.access_expires_at - ACCESS_TTL) < REUSE_LEEWAY:
        return
    grant.revoked_at = now
    await record_admin_event(
        db,
        actor=grant.user,
        event_type=AuditEventType.ai_tool_revoked,
        request=request,
        details={"name": grant.name, "owner": grant.user.email, "reason": "refresh_reused"},
    )
    await db.commit()


async def token(
    request: Request,
    db: AsyncSession,
    *,
    grant_type: str,
    client_id: str,
    client_secret: str | None,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    refresh_token: str,
    resource: str | None,
) -> JSONResponse:
    """/oauth/token for an MCP client. Called by app.api.oauth.token."""
    client = await db.get(McpClient, client_id)
    if client is None:
        return _token_error("invalid_client", "unknown client", 401)
    if client.secret_hash is not None and not (
        client_secret and verify_secret(client_secret, client.secret_hash)
    ):
        return _token_error("invalid_client", "bad client secret", 401)
    if not _resource_ok(resource):
        return _token_error("invalid_target", "resource must be this server's /mcp")

    now = datetime.now(UTC)
    if grant_type == "authorization_code":
        tenant_id = tenant_of(code, CODE_PREFIX)
        if tenant_id is None:
            return _token_error("invalid_grant", "code is invalid")
        await set_tenant_rls(db, tenant_id)
        row = (
            await db.execute(
                delete(McpAuthCode)
                .where(McpAuthCode.code_hash == hash_token(code), McpAuthCode.tenant_id == tenant_id)
                .returning(McpAuthCode)
            )
        ).scalar_one_or_none()
        if (
            row is None
            or row.expires_at <= now
            or row.client_id != client.client_id
            or row.redirect_uri != redirect_uri
            or not pkce_matches(code_verifier, row.code_challenge, "S256")
        ):
            await db.commit()
            return _token_error("invalid_grant", "code is invalid, expired, or already used")
        user = await _owner_ok(db, row.user_id, tenant_id)
        if user is None:
            await db.commit()
            return _token_error("invalid_grant", "the person who approved this is no longer an admin")

        # Reconnecting replaces the previous connection of this tool for this person.
        await db.execute(
            update(AiToolToken)
            .where(
                AiToolToken.tenant_id == tenant_id,
                AiToolToken.user_id == user.id,
                AiToolToken.client_id == client.client_id,
                AiToolToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        access = new_token(tenant_id)
        connection_id = uuid4()
        refresh = new_refresh_token(tenant_id, connection_id)
        name = _connection_name(client.client_name, row.redirect_uri)
        grant = AiToolToken(
            id=connection_id,
            tenant_id=tenant_id,
            user_id=user.id,
            name=name,
            token_hash=hash_token(access),
            key_hint=token_hint(refresh),
            can_write=row.can_write,
            created_at=now,
            expires_at=now + GRANT_TTL,
            client_id=client.client_id,
            refresh_hash=hash_token(refresh),
            access_expires_at=now + ACCESS_TTL,
        )
        db.add(grant)
        await db.flush()
        await record_admin_event(
            db,
            actor=user,
            event_type=AuditEventType.ai_tool_created,
            request=request,
            details={
                "name": name,
                "returns_to": urlsplit(row.redirect_uri).hostname or "",
                "access": "read_write" if row.can_write else "read",
                "connected_with": "oauth",
            },
        )
        await db.commit()
        return _token_response(access, refresh, row.can_write)

    if grant_type == "refresh_token":
        tenant_id = tenant_of(refresh_token, REFRESH_PREFIX)
        if tenant_id is None:
            return _token_error("invalid_grant", "refresh token is invalid")
        await set_tenant_rls(db, tenant_id)
        # Locked, so of two requests with the same token only one gets new ones.
        grant = await db.scalar(
            select(AiToolToken)
            .where(
                AiToolToken.refresh_hash == hash_token(refresh_token),
                AiToolToken.tenant_id == tenant_id,
            )
            .with_for_update()
        )
        if grant is None:
            await _end_if_reused(db, request, client, tenant_id, refresh_token, now)
        if (
            grant is None
            or grant.client_id != client.client_id
            or token_state(grant, now) != "active"
            or await _owner_ok(db, grant.user_id, tenant_id) is None
        ):
            return _token_error("invalid_grant", "refresh token is invalid, revoked, or expired")
        access = new_token(tenant_id)
        refresh = new_refresh_token(tenant_id, grant.id)
        grant.token_hash = hash_token(access)
        grant.refresh_hash = hash_token(refresh)
        grant.key_hint = token_hint(refresh)
        grant.access_expires_at = now + ACCESS_TTL
        grant.expires_at = now + GRANT_TTL
        await db.commit()
        return _token_response(access, refresh, grant.can_write)

    return _token_error("unsupported_grant_type", "use authorization_code or refresh_token")
