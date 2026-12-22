"""The backend serves each prerendered public page at its own address, and a real 404
for unknown paths, while API and OIDC routes keep answering as before."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import PAGES, mount_frontend
from app.security_headers import DEFAULT_POLICY, SecurityHeadersMiddleware, csp_hash


def _static(tmp_path: Path, *, prerendered: bool = True) -> Path:
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app-123.js").write_text("console.log(1)")
    (tmp_path / "index.html").write_text("home-en")
    (tmp_path / "robots.txt").write_text("User-agent: *")
    if prerendered:
        for name, body in {
            "no/index.html": "home-no",
            "privacy/index.html": "privacy-en",
            "personvern/index.html": "privacy-no",
            "dpa/index.html": "dpa-en",
            "databehandleravtale/index.html": "dpa-no",
            "terms/index.html": "terms-en",
            "vilkar/index.html": "terms-no",
            "no/guider/index.html": "guides",
            "no/guider/stenge-tilgang-ansatt-slutter/index.html": "guide-offboarding",
            "404.html": "not-found",
        }.items():
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).write_text(body)
    return tmp_path


def _client(static_dir: Path) -> TestClient:
    app = FastAPI()

    @app.get("/.well-known/openid-configuration")
    async def discovery():
        return {"issuer": "https://tenantaccess.me"}

    mount_frontend(app, static_dir)
    return TestClient(app)


def test_each_page_has_its_own_address(tmp_path: Path) -> None:
    client = _client(_static(tmp_path))
    for path, body in {
        "/": "home-en",
        "/?_=123": "home-en",
        "/no": "home-no",
        "/no/": "home-no",
        "/privacy": "privacy-en",
        "/personvern": "privacy-no",
        "/dpa": "dpa-en",
        "/databehandleravtale": "dpa-no",
        "/terms": "terms-en",
        "/vilkar": "terms-no",
        "/no/guider": "guides",
        "/no/guider/": "guides",
        "/no/guider/stenge-tilgang-ansatt-slutter": "guide-offboarding",
    }.items():
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.text == body, path
        assert response.headers["cache-control"] == "no-cache, must-revalidate"


def test_files_and_api_routes_still_answer(tmp_path: Path) -> None:
    client = _client(_static(tmp_path))
    assert client.get("/robots.txt").text == "User-agent: *"
    assert client.get("/assets/app-123.js").status_code == 200
    assert client.get("/.well-known/openid-configuration").json()["issuer"] == "https://tenantaccess.me"


def test_unknown_paths_are_a_real_404(tmp_path: Path) -> None:
    client = _client(_static(tmp_path))
    for path in ["/nope", "/no/such/page", "/no/guider/finnes-ikke", "/../etc/passwd", "/assets/missing.js",
                 "/a%00b", "/" + "a" * 5000]:
        response = client.get(path)
        assert response.status_code == 404, path
    assert client.get("/nope").text == "not-found"


def test_build_without_prerender_still_draws_every_page(tmp_path: Path) -> None:
    client = _client(_static(tmp_path, prerendered=False))
    assert client.get("/no").text == "home-en"
    assert client.get("/nope").status_code == 404
    assert client.get("/nope").text == "home-en"


def _directives(policy: str) -> dict[str, list[str]]:
    return {name: values for name, *values in (part.split() for part in policy.split(";"))}


def test_pages_only_run_our_own_scripts(tmp_path: Path) -> None:
    static = _static(tmp_path)
    ours, late = 'location.replace("/no")', "started()"
    (static / "index.html").write_text(
        f"<script>{ours}</script>"
        '<script type="application/ld+json">{"@type": "WebSite"}</script>'
        '<script type="module" crossorigin src="/assets/app-123.js"></script>'
    )
    (static / "404.html").write_text(f'<script type="module">{late}</script>')
    client = _client(static)
    client.app.add_middleware(SecurityHeadersMiddleware)

    policies = {client.get(path).headers["content-security-policy"] for path in ["/", "/no", "/nope"]}
    assert len(policies) == 1  # the same everywhere, so the edge copy can keep it
    policy = _directives(policies.pop())
    assert policy["script-src"] == [
        "'self'",
        *sorted([csp_hash(ours), csp_hash(late)]),
        "https://static.cloudflareinsights.com",
    ]
    assert policy["object-src"] == policy["frame-ancestors"] == ["'none'"]

    # JSON and files need nothing, so they allow nothing.
    for path in ["/.well-known/openid-configuration", "/robots.txt"]:
        assert client.get(path).headers["content-security-policy"] == DEFAULT_POLICY


def test_edge_worker_keeps_the_security_headers() -> None:
    worker = (Path(__file__).resolve().parents[2] / "cloudflare/edge/worker.js").read_text()
    kept = worker.split("const KEEP_HEADERS = [")[1].split("]")[0]
    for name in ["content-security-policy", "strict-transport-security", "x-frame-options"]:
        assert f'"{name}"' in kept


def test_every_page_is_listed_everywhere() -> None:
    """A new page also has to be in the edge Worker (or it is slow and answers 503 while
    Render sleeps) and in the sitemap (or search engines may not find it)."""
    repo = Path(__file__).resolve().parents[2]
    worker = (repo / "cloudflare/edge/worker.js").read_text()
    routes = (repo / "cloudflare/edge/wrangler.toml").read_text()
    sitemap = (repo / "frontend/public/sitemap.xml").read_text()
    for page in PAGES:
        path = f"/{page}"
        assert f'  "{path}",\n' in worker, path
        assert f'"tenantaccess.me{path}"' in routes, path
        assert f"<loc>https://tenantaccess.me{path}</loc>" in sitemap, path
