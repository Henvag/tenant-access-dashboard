"""Lightweight browser hardening headers for the API + SPA origin."""

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from app.config import settings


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
        # A small policy that breaks nothing on the pages we serve: no framing, no
        # plugins, and no <base> tag that could point relative links elsewhere.
        response.headers.setdefault(
            "Content-Security-Policy",
            "frame-ancestors 'none'; base-uri 'self'; object-src 'none'",
        )
        if settings.is_production:
            # Browsers then refuse plain HTTP to this site for a year.
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response
