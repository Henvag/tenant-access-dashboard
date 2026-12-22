import faulthandler
import os
import sys

# In production, if loading or starting the app takes over a minute, print every
# thread's stack to stderr once a minute so the deploy log shows where it is
# stuck. Cancelled once startup completes.
if os.environ.get("ENVIRONMENT", "").lower() == "production":
    faulthandler.dump_traceback_later(60, repeat=True, file=sys.stderr)

import asyncio
from contextlib import asynccontextmanager, suppress
import hmac
import re
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.api.ai_tools import router as ai_tools_router
from app.api.apps import router as apps_router
from app.api.ask import router as ask_router
from app.api.audit import router as audit_router
from app.api.auth import router as auth_router
from app.api.billing import router as billing_router
from app.api.company import router as company_router
from app.api.domains import router as domains_router
from app.api.invites import router as invites_router
from app.api.partners import router as partners_router
from app.api.oauth import router as oauth_router
from app.api.saml import router as saml_router
from app.api.users import router as users_router
from app.api.webhooks import router as webhooks_router
from app.auth.oidc import create_oauth
from app.body_limit import BodyLimitMiddleware
from app.bad_input import add_bad_input_handler
from app.config import STATIC_DIR, settings
from app.db import SessionLocal, engine
from app.demo import enforce_demo_read_only
from app.health import database_reachable
from app.logging_config import configure_logging
from app.mcp.oauth import router as mcp_oauth_router
from app.mcp.server import router as mcp_router
from app.observability import RequestIdMiddleware
from app.rls_guard import ensure_rls_enforced
from app.security_headers import SecurityHeadersMiddleware, pages_policy


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(json_logs=settings.is_production)
    await ensure_rls_enforced(engine)
    app.state.oauth = create_oauth(settings)
    sender = None
    if settings.webhooks_worker_enabled:
        from app.webhooks.worker import run_forever

        sender = asyncio.create_task(run_forever(SessionLocal))
    provisioner = None
    if settings.provisioning_worker_enabled:
        from app.provisioning.worker import run_forever as run_provisioning

        provisioner = asyncio.create_task(run_provisioning(SessionLocal))
    cleaner = None
    if settings.audit_retention_enabled:
        from app.auth.retention import run_forever as run_retention

        cleaner = asyncio.create_task(run_retention(SessionLocal))
    faulthandler.cancel_dump_traceback_later()
    yield
    for task in (sender, provisioner, cleaner):
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    title="Tenant Access Dashboard",
    lifespan=lifespan,
    # The interactive API docs list every route and its parameters; not needed in production.
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None if settings.is_production else "/redoc",
    openapi_url=None if settings.is_production else "/openapi.json",
    # Applies to every route: a demo session can read but never write.
    dependencies=[Depends(enforce_demo_read_only)],
)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret,
    max_age=settings.session_max_age_seconds,
    same_site="lax",
    https_only=settings.is_production,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(SecurityHeadersMiddleware)
# Assign/echo X-Request-ID and emit structured access logs.
app.add_middleware(RequestIdMiddleware)
# Outermost, so an oversized body is refused before any other layer reads it.
app.add_middleware(BodyLimitMiddleware)
add_bad_input_handler(app)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(audit_router)
app.include_router(apps_router)
app.include_router(ai_tools_router)
app.include_router(mcp_router)
app.include_router(mcp_oauth_router)
app.include_router(ask_router)
app.include_router(company_router)
app.include_router(domains_router)
app.include_router(webhooks_router)
app.include_router(invites_router)
app.include_router(partners_router)
app.include_router(billing_router)
app.include_router(oauth_router)
app.include_router(saml_router)


@app.get("/health")
async def health():
    """Liveness only, without touching the database.

    Render calls this every 5 seconds while the server is up, and the edge Worker calls it
    to wake the server. A database query here kept Neon awake around the clock and used
    most of its free monthly compute. The database is still checked at startup (the RLS
    check), so a deploy that can't reach it fails; use /health/db to check it on demand.
    """
    return {"status": "ok"}


@app.get("/health/db")
async def health_db(response: Response):
    """Database readiness, for people and the daily check. Wakes Neon if it is asleep."""
    db_ok = await database_reachable()
    body = {
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else "unavailable",
    }
    if not db_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return body


@app.get("/internal/outline-database-url")
async def outline_database_url(authorization: str | None = Header(default=None)):
    """Token-gated helper so Outline can reuse dashboard Postgres credentials
    against a dedicated `outline` database (free tier = one Postgres instance)."""
    token = os.environ.get("OUTLINE_DB_BOOTSTRAP_TOKEN", "")
    expected = f"Bearer {token}".encode()
    if not token or not hmac.compare_digest((authorization or "").encode(), expected):
        raise HTTPException(status_code=404, detail="Not found")
    # Outline needs owner rights on its own database, not the restricted app role.
    raw = os.environ.get("MIGRATION_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
    if not raw:
        raise HTTPException(status_code=503, detail="DATABASE_URL unset")
    rewritten = re.sub(r"/[^/?]+(\?|$)", r"/outline\1", raw, count=1)
    rewritten = rewritten.replace("postgresql+asyncpg://", "postgres://", 1)
    rewritten = rewritten.replace("postgresql://", "postgres://", 1)
    return PlainTextResponse(rewritten)


# The public pages, prerendered at build time (frontend/scripts/prerender.mjs), by the
# path they answer. Keep in step with frontend/src/routes.ts.
PAGES = {
    "": "index.html",
    "no": "no/index.html",
    "privacy": "privacy/index.html",
    "personvern": "personvern/index.html",
    "dpa": "dpa/index.html",
    "databehandleravtale": "databehandleravtale/index.html",
    "terms": "terms/index.html",
    "vilkar": "vilkar/index.html",
    # Norwegian guides and English comparisons (frontend/src/guides.ts).
    "no/guider": "no/guider/index.html",
    "no/guider/stenge-tilgang-ansatt-slutter": "no/guider/stenge-tilgang-ansatt-slutter/index.html",
    "no/guider/grafana-innlogging-microsoft-365": "no/guider/grafana-innlogging-microsoft-365/index.html",
    "compare": "compare/index.html",
    "compare/cloudflare-access": "compare/cloudflare-access/index.html",
    "compare/entra-id-free": "compare/entra-id-free/index.html",
    "compare/authentik-keycloak": "compare/authentik-keycloak/index.html",
}


def mount_frontend(app: FastAPI, static_dir: Path) -> None:
    index = static_dir / "index.html"
    if not index.is_file():
        return

    assets = static_dir / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    # no-cache stores the latest document and forces the next visit to
    # revalidate it. no-store left the previously cached index.html in place,
    # so sign-in kept opening that older shell.
    index_headers = {
        "Cache-Control": "no-cache, must-revalidate",
        "Content-Security-Policy": pages_policy(static_dir),
    }
    static_root = static_dir.resolve()

    def page_file(name: str):
        # A build without the prerender step only has index.html; it draws every page.
        candidate = static_dir / PAGES[name]
        return candidate if candidate.is_file() else index

    not_found = static_dir / "404.html"

    @app.get("/")
    async def spa_root():
        return FileResponse(page_file(""), headers=index_headers)

    @app.get("/{full_path:path}")
    async def spa_fallback(full_path: str):
        page = full_path.strip("/")
        if page in PAGES:
            return FileResponse(page_file(page), headers=index_headers)
        try:
            candidate = (static_dir / full_path).resolve()
            found = candidate.is_relative_to(static_root) and candidate.is_file()
        except (OSError, ValueError):  # a name too long, or with a NUL character
            found = False
        if found:
            is_page = candidate.suffix == ".html"
            return FileResponse(candidate, headers=index_headers if is_page else None)
        # A real 404, so search engines don't index unknown addresses as the front page.
        return FileResponse(
            not_found if not_found.is_file() else index,
            status_code=status.HTTP_404_NOT_FOUND,
            headers=index_headers,
        )


mount_frontend(app, STATIC_DIR)
