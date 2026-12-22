"""Browser hardening headers for the API and the pages.

Every response gets a Content-Security-Policy. The default allows nothing, which is right
for JSON. Each kind of page brings its own: ``pages_policy`` for the dashboard and public
pages, and small ones next to the consent page (app/mcp/oauth.py) and the SAML hand-over
page (app/api/saml.py).
"""

import base64
import hashlib
import re
from collections.abc import Iterable
from pathlib import Path

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from app.config import settings


# Cloudflare adds its Web Analytics script to our pages on the way out. It reports to
# /cdn-cgi/rum on our own address, or to cloudflareinsights.com.
_ANALYTICS_SCRIPT = "https://static.cloudflareinsights.com"
_ANALYTICS_REPORTS = "https://cloudflareinsights.com"

DEFAULT_POLICY = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
# The interactive API docs, off in production, load their scripts from a CDN.
_DOCS_POLICY = "frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
_DOCS_PATHS = frozenset({"/docs", "/redoc"})

_SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.DOTALL | re.IGNORECASE)
_ATTR = re.compile(r"""\b(src|type)\s*=\s*["']?([^"'\s>]*)""", re.IGNORECASE)


def csp_hash(source: str) -> str:
    """The CSP name of one exact inline script or style."""
    digest = hashlib.sha256(source.encode()).digest()
    return f"'sha256-{base64.b64encode(digest).decode()}'"


def inline_script_hashes(pages: Iterable[Path]) -> list[str]:
    """Hashes of the inline scripts in our own built pages. Data such as JSON-LD never
    runs, so it needs none."""
    found = set()
    for page in pages:
        for attrs, body in _SCRIPT.findall(page.read_text(encoding="utf-8")):
            named = {name.lower(): value.lower() for name, value in _ATTR.findall(attrs)}
            if "src" not in named and named.get("type", "") in ("", "module", "text/javascript"):
                found.add(csp_hash(body))
    return sorted(found)


def pages_policy(static_dir: Path) -> str:
    """The policy for the built pages. Hashes, not nonces: the edge Worker keeps copies of
    the pages, so nothing in them or in this header may change per request."""
    inline = inline_script_hashes(static_dir.rglob("*.html"))
    return "; ".join(
        [
            "default-src 'self'",
            " ".join(["script-src 'self'", *inline, _ANALYTICS_SCRIPT]),
            # The prerendered pages carry style="" attributes, which a hash can't cover.
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob:",
            "font-src 'self' data:",
            f"connect-src 'self' {_ANALYTICS_REPORTS}",
            "frame-src 'none'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        ]
    )


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        # Hashed /assets files can be cached. Everything else is the SPA shell
        # or a cookie-authenticated API response, and a cached copy is what
        # makes a just-finished sign-in look like the previous page.
        if not request.url.path.startswith("/assets"):
            response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            _DOCS_POLICY if request.url.path in _DOCS_PATHS else DEFAULT_POLICY,
        )
        if settings.is_production:
            # Browsers then refuse plain HTTP to this site for a year.
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response
