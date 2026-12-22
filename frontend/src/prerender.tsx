import { StrictMode } from "react";
import { renderToString } from "react-dom/server";
import DpaPage, { DPA_COPY } from "./DpaPage";
import GuidePage from "./GuidePage";
import { GuideMatch } from "./guides";
import { Lang, LanguageProvider, pageTitle, translate } from "./i18n";
import Landing, { FAQ, MAKER_URL } from "./Landing";
import NotFoundPage from "./NotFoundPage";
import PrivacyPage, { PRIVACY_COPY } from "./PrivacyPage";
import { PageId } from "./routes";
import TermsPage, { TERMS_COPY } from "./TermsPage";

export { PAGE_PATHS } from "./routes";
export { ALL_GUIDE_PAGES, guidePath, guideTitle } from "./guides";

/**
 * Build-time entry used by scripts/prerender.mjs. It draws each public page the way the
 * browser's first render draws it, so the browser can hydrate the HTML instead of
 * replacing it.
 */
export function renderPage(page: PageId | "notFound", lang: Lang): string {
  const body =
    page === "home" ? (
      <Landing initialErrorCode={null} denial={null} continueApp={null} inviteToken={null} initialTab="signin" />
    ) : page === "privacy" ? (
      <PrivacyPage />
    ) : page === "dpa" ? (
      <DpaPage />
    ) : page === "terms" ? (
      <TermsPage />
    ) : (
      <NotFoundPage />
    );
  return renderToString(
    <StrictMode>
      <LanguageProvider initialLang={lang}>{body}</LanguageProvider>
    </StrictMode>,
  );
}

export { pageTitle };

/** The search-result snippet of each page. */
export function pageDescription(page: PageId | "notFound", lang: Lang): string {
  if (page === "privacy") return PRIVACY_COPY[lang].lead;
  if (page === "dpa") return DPA_COPY[lang].lead;
  if (page === "terms") return TERMS_COPY[lang].lead;
  if (page === "notFound") return translate(lang, "notFound.body");
  return lang === "no"
    ? "Teamet logger inn med Google eller Microsoft. Du bestemmer hvem som kan åpne Grafana, Outline, Gitea og de andre verktøyene selskapet drifter. Laget for små selskaper, på norsk og engelsk."
    : "Your team signs in with Google or Microsoft. You decide who may open Grafana, Outline, Gitea and the other tools your company hosts. Made for small companies, in English and Norwegian.";
}

/** The one-line summary in link previews. */
export function previewDescription(lang: Lang): string {
  return translate(lang, "landing.title");
}

/** A guide or comparison, or the list of them when guide is null. */
export function renderGuide(page: GuideMatch): string {
  return renderToString(
    <StrictMode>
      <LanguageProvider initialLang={page.collection.lang}>
        <GuidePage {...page} />
      </LanguageProvider>
    </StrictMode>,
  );
}


const ORIGIN = "https://tenantaccess.me";

/** The one sentence that says which Tenant Access this is. The same words are in the FAQ,
 * README, GitHub description, llms.txt and comparison pages; change them together. */
const IDENTITY: Record<Lang, string> = {
  en: "Tenant Access (tenantaccess.me) is sign-in and access control for self-hosted tools, made by Teknologihjelpen in Bergen, Norway.",
  no: "Tenant Access (tenantaccess.me) er innlogging og tilgangsstyring for verktøy dere drifter selv, laget av Teknologihjelpen i Bergen.",
};

/**
 * schema.org facts for the front page, written into a JSON-LD script tag by
 * scripts/prerender.mjs. They tell search engines and AI assistants which "Tenant
 * Access" this is and who makes it (other products share the name). Everything here
 * is fixed at build time: a value that changed per response would make the edge
 * Worker store a new copy on every fetch (docs/handbook/04-runbooks.md).
 */
export function structuredData(lang: Lang): object {
  const t = (key: string) => translate(lang, key as "faq.q1");
  const inLanguage = lang === "no" ? "nb" : "en";
  const maker = {
    "@type": "Organization",
    "@id": `${MAKER_URL}/#organization`,
    name: "Teknologihjelpen",
    url: MAKER_URL,
    logo: `${MAKER_URL}/bilder/logo/teknologihjelpen-logo-512.png`,
    email: "post@teknologihjelpen.no",
    taxID: "829416042",
    address: { "@type": "PostalAddress", addressLocality: "Bergen", addressCountry: "NO" },
    sameAs: ["https://virksomhet.brreg.no/nb/oppslag/enheter/829416042"],
  };
  const app = {
    "@type": "SoftwareApplication",
    "@id": `${ORIGIN}/#software`,
    name: "Tenant Access",
    url: `${ORIGIN}/`,
    description: IDENTITY[lang],
    applicationCategory: "SecurityApplication",
    operatingSystem: "Web",
    inLanguage: ["en", "nb"],
    image: `${ORIGIN}/og-image.png`,
    publisher: { "@id": maker["@id"] },
    offers: { "@type": "Offer", name: "Free", price: "0", priceCurrency: "NOK" },
    sameAs: [
      "https://github.com/Henvag/tenant-access-dashboard",
      "https://claude.ai/directory/connectors/tenant-access",
    ],
  };
  const site = {
    "@type": "WebSite",
    "@id": `${ORIGIN}/#website`,
    name: "Tenant Access",
    url: `${ORIGIN}/`,
    inLanguage: ["en", "nb"],
    publisher: { "@id": maker["@id"] },
  };
  const faq = {
    "@type": "FAQPage",
    inLanguage,
    mainEntity: FAQ.map((n) => ({
      "@type": "Question",
      name: t(`faq.q${n}`),
      acceptedAnswer: {
        "@type": "Answer",
        text: n === 2 ? t("feature.apps.body") : t(`faq.a${n}`),
      },
    })),
  };
  return { "@context": "https://schema.org", "@graph": [maker, app, site, faq] };
}
