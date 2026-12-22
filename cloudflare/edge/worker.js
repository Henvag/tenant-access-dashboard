// Tenant Access edge copy: serves the public pages from Cloudflare so they open at once,
// even while the free Render server is asleep.
//
// Only the paths listed in wrangler.toml reach this Worker. Every other request (sign-in,
// /oauth, /.well-known, the API) goes straight to Render without passing through here.
//
// How it works:
//  - The public pages (/, /no, /privacy, /personvern, /dpa, /databehandleravtale) are kept
//    in Workers KV. A visit gets
//    the stored copy straight away, and in the background the Worker asks Render for a
//    fresh one at most every ten minutes, wakes Render at most once a minute, and stores a
//    page only if its content changed.
//  - If KV fails (for example the free plan's daily limit is used up), the visit is passed
//    to Render as it would be without this Worker.
//  - The scripts, styles, fonts and images those pages load (/assets/...) are kept too.
//  - Anything that can't be answered from KV is passed to Render unchanged.
//
// Turning it off: remove the routes (or delete the Worker). Render serves the same pages
// itself, so nothing else needs to change.

const PAGES = new Set([
  "/",
  "/no",
  "/privacy",
  "/personvern",
  "/dpa",
  "/databehandleravtale",
  "/terms",
  "/vilkar",
  "/no/guider",
  "/no/guider/stenge-tilgang-ansatt-slutter",
  "/no/guider/grafana-innlogging-microsoft-365",
  "/compare",
  "/compare/cloudflare-access",
  "/compare/entra-id-free",
  "/compare/authentik-keycloak",
]);
// Files search engines and AI assistants fetch. A 503 from a sleeping Render here makes Google treat the
// whole site as blocked (robots.txt) or the sitemap as unreadable, and keeps showing an
// old icon in search results (Google's favicon fetcher got the "Application loading" page).
const CRAWLER_FILES = new Set([
  "/robots.txt",
  "/sitemap.xml",
  "/llms.txt",
  "/favicon.ico",
  "/favicon.svg",
  "/icon.svg",
  "/icon-48.png",
  "/icon-96.png",
  "/icon-192.png",
  "/apple-touch-icon.png",
]);
// Public JSON the front page reads, the same for every visitor.
const PUBLIC_JSON = new Set(["/billing/plans"]);
// Videos are fetched in byte ranges, which KV copies don't answer. They go to Render.
const PASS_THROUGH_ASSET = /\.(mp4|webm)$/;
// How often one Cloudflare location wakes Render (cheap, no KV).
const WAKE_SECONDS = 60;
// How often one Cloudflare location asks Render for fresh copies of the pages. Each round
// reads one KV key per page, and KV allows 100,000 reads a day on the free plan.
const REFRESH_SECONDS = 600;
// KV holds values up to 25 MiB.
const MAX_BYTES = 20 * 1024 * 1024;
// Headers from Render worth keeping on the stored copy.
const KEEP_HEADERS = [
  "content-type",
  "x-content-type-options",
  "x-frame-options",
  "referrer-policy",
  "permissions-policy",
  "content-security-policy",
  "strict-transport-security",
];

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    // Routes match exact paths, so a request with a query string, or any method other
    // than GET, only gets here for /assets/*. Pass those through as they are.
    if (request.method !== "GET" || url.search) return fetch(request);
    try {
      if (url.pathname.startsWith("/assets/")) return await asset(request, url, env, ctx);
      if (PAGES.has(url.pathname) || PUBLIC_JSON.has(url.pathname) || CRAWLER_FILES.has(url.pathname)) {
        return await page(url, env, ctx);
      }
    } catch (error) {
      console.error("edge copy failed, passing to Render", error);
    }
    return fetch(request);
  },
};

async function page(url, env, ctx) {
  const key = `page:${url.pathname}`;
  const stored = await env.PAGES.getWithMetadata(key, "arrayBuffer");
  ctx.waitUntil(refreshIfDue(url, env).catch((error) => console.error("refresh failed", error)));
  if (stored.value) return respond(stored.value, stored.metadata, "hit");

  // Nothing stored yet: wait for Render this once, then keep the copy.
  const fresh = await fetchClean(url);
  if (!storable(fresh)) return fresh;
  const body = await fresh.arrayBuffer();
  const metadata = metadataFor(fresh, await digest(body, fresh));
  ctx.waitUntil(storePage(key, body, metadata, url, env).catch((error) => console.error("store failed", error)));
  return respond(body, metadata, "miss");
}

async function asset(request, url, env, ctx) {
  if (PASS_THROUGH_ASSET.test(url.pathname)) return fetch(request);
  const key = `asset:${url.pathname}`;
  const stored = await env.PAGES.getWithMetadata(key, "arrayBuffer");
  if (stored.value) return respond(stored.value, stored.metadata, "hit", true);
  const fresh = await fetch(request);
  if (!storable(fresh)) return fresh;
  const body = await fresh.arrayBuffer();
  const metadata = metadataFor(fresh, null);
  if (body.byteLength <= MAX_BYTES) {
    ctx.waitUntil(env.PAGES.put(key, body, { metadata }).catch((error) => console.error("store failed", error)));
  }
  return respond(body, metadata, "miss", true);
}

/** Wake Render at most once a minute per location, and ask it for fresh copies of all
 * the public pages at most once every ten minutes, so a visit to one page also keeps the
 * others current. The "already done" markers live in the Cache API, which costs nothing. */
async function refreshIfDue(url, env) {
  if (!(await claim("https://edge-wake.invalid/", WAKE_SECONDS))) return;

  // Wake the server (and its database) now, so a sign-in a few seconds later is quick.
  const wake = fetch(new URL("/health", url.origin), { headers: { "User-Agent": "tenant-access-edge" } })
    .then((response) => response.body?.cancel())
    .catch(() => undefined);

  if (!(await claim("https://edge-refresh.invalid/", REFRESH_SECONDS))) return await wake;

  // The page being visited first.
  for (const path of new Set([url.pathname, ...PAGES, ...PUBLIC_JSON, ...CRAWLER_FILES])) {
    await refreshOne(new URL(path, url.origin), env).catch((error) =>
      console.error(`refresh of ${path} failed`, error),
    );
  }
  await wake;
}

/** True the first time it's called in a period for this location, false after that. */
async function claim(name, seconds) {
  const cache = caches.default;
  const marker = new Request(name);
  if (await cache.match(marker)) return false;
  await cache.put(marker, new Response("", { headers: { "Cache-Control": `max-age=${seconds}` } }));
  return true;
}

async function refreshOne(url, env) {
  const fresh = await fetchClean(url);
  if (!storable(fresh)) return fresh.body?.cancel();
  const body = await fresh.arrayBuffer();
  const hash = await digest(body, fresh);
  const key = `page:${url.pathname}`;
  const current = await env.PAGES.getWithMetadata(key, "stream");
  current.value?.cancel();
  // KV allows 1,000 writes a day on the free plan, so only write what changed.
  if (current.metadata?.hash !== hash) {
    await storePage(key, body, metadataFor(fresh, hash), url, env);
  }
}

/** Keep a page, and every /assets file it needs, so the stored page never points at a
 * file Render has since replaced. */
async function storePage(key, body, metadata, url, env) {
  if (metadata.type.startsWith("text/html")) {
    await storeAssets(new TextDecoder().decode(body), url, env, new Set());
  }
  await env.PAGES.put(key, body, { metadata });
}

async function storeAssets(text, url, env, seen) {
  const paths = new Set(text.match(/\/assets\/[A-Za-z0-9._-]+/g) ?? []);
  // Scripts load their other chunks by a path relative to /assets/, such as "./index-abc.js".
  for (const [, name] of text.matchAll(/"\.\/([A-Za-z0-9._-]+\.js)"/g)) paths.add(`/assets/${name}`);
  for (const path of paths) {
    if (seen.has(path) || PASS_THROUGH_ASSET.test(path)) continue;
    seen.add(path);
    const key = `asset:${path}`;
    const existing = await env.PAGES.getWithMetadata(key, "stream");
    if (existing.value) {
      existing.value.cancel();
      continue; // asset names carry a content hash, so a stored one never changes
    }
    const response = await fetchClean(new URL(path, url.origin)).catch(() => null);
    if (!response || !storable(response)) continue;
    const body = await response.arrayBuffer();
    if (body.byteLength > MAX_BYTES) continue;
    const metadata = metadataFor(response, null);
    await env.PAGES.put(key, body, { metadata });
    // Scripts and styles point at further files (chunks, fonts, images).
    if (/\.(js|css)$/.test(path)) await storeAssets(new TextDecoder().decode(body), url, env, seen);
  }
}

/** A request to Render with no cookies or other visitor headers, so the copy is the
 * same page any visitor gets. */
function fetchClean(url) {
  return fetch(url.toString(), {
    headers: { Accept: "*/*", "User-Agent": "tenant-access-edge" },
    redirect: "manual",
  });
}

function storable(response) {
  const length = Number(response.headers.get("content-length") || 0);
  return response.status === 200 && !response.headers.has("set-cookie") && length <= MAX_BYTES;
}

function metadataFor(response, hash) {
  const headers = {};
  for (const name of KEEP_HEADERS) {
    const value = response.headers.get(name);
    if (value) headers[name] = value;
  }
  return { type: headers["content-type"] || "application/octet-stream", headers, hash };
}

function respond(body, metadata, state, hashedName = false) {
  const headers = new Headers(metadata?.headers ?? {});
  const type = metadata?.type ?? "";
  if (type.startsWith("text/html")) {
    // Same as Render: the browser always checks for a newer page.
    headers.set("Cache-Control", "no-cache, must-revalidate");
  } else if (type.includes("json")) {
    headers.set("Cache-Control", "no-store");
  } else if (hashedName) {
    // /assets files carry a content hash in their name, so they never change.
    headers.set("Cache-Control", "public, max-age=31536000, immutable");
  } else {
    // robots.txt, sitemap.xml and the icons keep their names when they change.
    headers.set("Cache-Control", "public, max-age=3600");
  }
  headers.set("X-Edge-Copy", state);
  return new Response(body, { status: 200, headers });
}

/** Hash of a page's content and of the headers kept with it, so that a new security
 * policy reaches KV even when the page itself is the same.
 *
 * Ignores what Cloudflare changes on every response: Email Obfuscation encodes each email
 * address with a new random key per request, so without this every page with a mailto
 * link looked changed on every refresh and was written to KV again (that used up half the
 * 1,000 daily writes in 12 minutes on 2026-11-30). */
async function digest(body, response) {
  let content = body;
  try {
    const text = new TextDecoder("utf-8", { fatal: true })
      .decode(body)
      .replace(/\/cdn-cgi\/l\/email-protection#[0-9a-f]+/g, "/cdn-cgi/l/email-protection")
      .replace(/data-cfemail="[0-9a-f]+"/g, 'data-cfemail=""');
    content = new TextEncoder().encode(text);
  } catch {
    // An image (the icons): hash the bytes as they are.
  }
  // One short hash of both: KV allows 1,024 bytes of metadata, headers included.
  const headers = KEEP_HEADERS.map((name) => response.headers.get(name) ?? "").join("\n");
  return sha256(new TextEncoder().encode(`${await sha256(content)}\n${headers}`));
}

async function sha256(bytes) {
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(hash)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
