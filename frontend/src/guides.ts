import aboutTenantAccess from "./compare/about-tenant-access.md?raw";
import authentikKeycloak from "./compare/authentik-keycloak.md?raw";
import cloudflareAccess from "./compare/cloudflare-access.md?raw";
import entraIdFree from "./compare/entra-id-free.md?raw";
import grafanaMicrosoft from "./guides/grafana-innlogging-microsoft-365.md?raw";
import offboarding from "./guides/stenge-tilgang-ansatt-slutter.md?raw";
import type { Lang } from "./i18n";

/**
 * Articles written in Markdown and prerendered to static HTML (scripts/prerender.mjs):
 * the Norwegian how-to guides under /no/guider (src/guides/) and the English comparison
 * pages under /compare (src/compare/). Adding one: add the file, add it here, and add its
 * path to backend/app/main.py, cloudflare/edge (worker.js and wrangler.toml) and
 * public/sitemap.xml. backend/tests/test_frontend_pages.py fails if one is forgotten.
 */
export type Guide = {
  slug: string;
  title: string;
  /** The search-result snippet, and the line under the title on the list page. */
  description: string;
  body: string;
};

/** A set of articles in one language, with a list page at `path`. */
export type Collection = {
  path: string;
  lang: Lang;
  title: string;
  /** Title in link previews of the list page. */
  previewTitle: string;
  description: string;
  back: string;
  guides: Guide[];
};

export const GUIDES: Collection = {
  path: "/no/guider",
  lang: "no",
  title: "Guider",
  previewTitle: "Guider fra Tenant Access",
  description:
    "Praktiske guider på norsk om innlogging, tilgangsstyring og hva som må stenges når noen slutter, for små bedrifter som drifter egne verktøy.",
  back: "Tilbake til Tenant Access",
  guides: [
    {
      slug: "stenge-tilgang-ansatt-slutter",
      title: "Sjekkliste: stenge tilgang når en ansatt slutter",
      description:
        "En praktisk sjekkliste for små bedrifter: hva som må stenges i Microsoft 365, på PC-en og i verktøyene dere drifter selv når en ansatt slutter.",
      body: offboarding,
    },
    {
      slug: "grafana-innlogging-microsoft-365",
      title: "Slik setter du opp Grafana-innlogging med Microsoft 365",
      description:
        "Steg for steg: la de ansatte logge inn i Grafana med Microsoft 365-kontoen sin (Microsoft Entra ID), og styr hvem som blir Viewer, Editor og Admin.",
      body: grafanaMicrosoft,
    },
  ],
};

/** Each comparison says when the other product is the better pick, and ends with the
 * same section on what speaks against Tenant Access. */
const comparison = (guide: Guide): Guide => ({
  ...guide,
  body: `${guide.body.trimEnd()}\n\n${aboutTenantAccess}`,
});

export const COMPARISONS: Collection = {
  path: "/compare",
  lang: "en",
  title: "Comparisons",
  previewTitle: "Tenant Access compared with other products",
  description:
    "How Tenant Access compares with Cloudflare Access, Microsoft Entra ID Free, authentik and Keycloak for a small company, and when the others are the better pick.",
  back: "Back to Tenant Access",
  guides: [
    comparison({
      slug: "cloudflare-access",
      title: "Tenant Access vs Cloudflare Access",
      description:
        "Cloudflare Access is free up to 50 users and guards the address. Tenant Access is the sign-in inside the tool. When to pick which for self-hosted tools.",
      body: cloudflareAccess,
    }),
    comparison({
      slug: "entra-id-free",
      title: "Tenant Access vs Microsoft Entra ID Free",
      description:
        "Microsoft 365 already includes single sign-on through Entra ID Free. When that is enough for your self-hosted tools, and when Tenant Access helps.",
      body: entraIdFree,
    }),
    comparison({
      slug: "authentik-keycloak",
      title: "Tenant Access vs authentik and Keycloak",
      description:
        "authentik and Keycloak are open source and run on your own server. Tenant Access is hosted and does less. When to pick which for a small company.",
      body: authentikKeycloak,
    }),
  ],
};

export const COLLECTIONS: Collection[] = [GUIDES, COMPARISONS];

export type GuideMatch = {
  collection: Collection;
  /** null: the list page. */
  guide: Guide | null;
};

export function guidePath({ collection, guide }: GuideMatch): string {
  return guide ? `${collection.path}/${guide.slug}` : collection.path;
}

/** The list page of every collection, followed by its articles. */
export const ALL_GUIDE_PAGES: GuideMatch[] = COLLECTIONS.flatMap((collection) => [
  { collection, guide: null },
  ...collection.guides.map((guide) => ({ collection, guide })),
]);

/** null: not a guide or comparison address. */
export function matchGuide(pathname: string): GuideMatch | null {
  const path = pathname.replace(/\/+$/, "");
  return ALL_GUIDE_PAGES.find((page) => guidePath(page) === path) ?? null;
}

export function guideTitle({ collection, guide }: GuideMatch): string {
  const title = guide ? guide.title : collection.title;
  // The comparison titles already name the product.
  return title.includes("Tenant Access") ? title : `${title} · Tenant Access`;
}
