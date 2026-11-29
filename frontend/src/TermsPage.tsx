import BrandMark from "./BrandMark";
import { Lang, useLang } from "./i18n";
import LanguageToggle from "./LanguageToggle";
import { pagePath } from "./routes";

type Section = { title: string; paragraphs: string[] };

type Copy = {
  title: string;
  version: string;
  lead: string;
  back: string;
  privacyLink: string;
  dpaLink: string;
  sections: Section[];
};

/*
 * The terms of service between Teknologihjelpen and each company that uses Tenant Access.
 * Personal data is covered by the data processing agreement (DpaPage.tsx), not here.
 * Change both languages in the same pull request and bump the version date.
 */
export const TERMS_COPY: Record<Lang, Copy> = {
  en: {
    title: "Terms of service",
    version: "Version of 29 November 2026.",
    lead: "The terms for using Tenant Access, including its connectors for AI assistants.",
    back: "Back to Tenant Access",
    privacyLink: "Privacy and hosting",
    dpaLink: "Data processing agreement",
    sections: [
      {
        title: "1. Who we are",
        paragraphs: [
          "Tenant Access is run by Teknologihjelpen, org. no. 829 416 042, Norway, post@teknologihjelpen.no (\"we\").",
          "These terms apply to the company that registers on Tenant Access (\"you\") and to everyone who signs in to it. The person who registers a company accepts them on the company's behalf, and confirms that they may do so.",
        ],
      },
      {
        title: "2. The service",
        paragraphs: [
          "Tenant Access lets your people sign in with Google or Microsoft, decides who may open the apps you connect, keeps an audit log, and offers Ask and connectors for AI assistants.",
          "We may change, add or remove features. If a change takes away something your plan includes, we tell the owner by email at least 30 days before.",
        ],
      },
      {
        title: "3. Your account",
        paragraphs: [
          "You decide who joins your company, who is an admin and which apps each person may open. Admins act for the company, and you are responsible for what they do in Tenant Access.",
          "Keep the Google or Microsoft accounts used to sign in secure, and switch people off when they leave.",
        ],
      },
      {
        title: "4. AI assistants and connectors",
        paragraphs: [
          "An admin can connect an AI assistant, such as Claude, ChatGPT or Codex, through our MCP server or an AI tool token. The assistant then acts as that admin, in that company only, with the access the admin chose: read-only or read and write.",
          "You are responsible for what you ask the assistant to do and for the actions you approve, such as deactivating a person. Every tool call is recorded in your audit log, and an admin can remove the access at any time under AI tools.",
          "The AI assistant is a separate service run by its own provider. What you send to it, and what it receives from Tenant Access to answer you, is handled under that provider's terms and privacy policy, not ours.",
        ],
      },
      {
        title: "5. Acceptable use",
        paragraphs: [
          "Do not use Tenant Access to break the law or anyone's rights, to get into a company or app you have no right to, to test or attack its security without our written permission, or to put a heavy or automated load on it beyond normal use.",
          "We may suspend a company or a person that breaks this section, and we tell the owner why unless the law stops us.",
        ],
      },
      {
        title: "6. Plans and payment",
        paragraphs: [
          "The Free plan costs nothing. Paid plans have one price per company in Norwegian kroner, shown on the pricing section of tenantaccess.me, and are paid in advance by card or Vipps through Stripe, monthly or yearly.",
          "You can cancel at any time under Billing. The plan then runs until the end of the period you paid for, and the company moves to the Free plan. We do not refund the rest of a period, unless the law requires it.",
          "We give at least 30 days' notice by email before changing the price of a plan you are on.",
        ],
      },
      {
        title: "7. Your data",
        paragraphs: [
          "Your company's data belongs to you. We process personal data only as described in the data processing agreement and the privacy page.",
          "The owner can export the audit log as CSV and delete the company at any time under Organization.",
        ],
      },
      {
        title: "8. Availability",
        paragraphs: [
          "We work to keep Tenant Access running and secure, but we do not promise it will always be available or free of errors. It runs on hosting that can take up to 30 seconds to wake after a quiet period, and it may be down for maintenance.",
        ],
      },
      {
        title: "9. Liability",
        paragraphs: [
          "Tenant Access is provided as it is. As far as the law allows, we are not liable for indirect loss, such as lost profit or lost data, and our total liability in any year is limited to what you paid us in the 12 months before the claim.",
          "Nothing in these terms limits liability that cannot be limited under Norwegian law, such as for gross negligence or intent.",
        ],
      },
      {
        title: "10. Ending",
        paragraphs: [
          "You can stop using Tenant Access at any time by deleting your company. We can end these terms with 30 days' notice by email to the owner, or at once if you seriously break them.",
        ],
      },
      {
        title: "11. Changes and law",
        paragraphs: [
          "We may update these terms. For changes that matter, we tell the owner by email at least 30 days before they apply.",
          "Norwegian law applies, and disputes belong to the Norwegian courts. If the English and the Norwegian version differ, the Norwegian one applies.",
        ],
      },
    ],
  },
  no: {
    title: "Vilkår for bruk",
    version: "Versjon av 29. november 2026.",
    lead: "Vilkårene for å bruke Tenant Access, også tilkoblingene for KI-assistenter.",
    back: "Tilbake til Tenant Access",
    privacyLink: "Personvern og drift",
    dpaLink: "Databehandleravtale",
    sections: [
      {
        title: "1. Hvem vi er",
        paragraphs: [
          "Tenant Access drives av Teknologihjelpen, org.nr. 829 416 042, Norge, post@teknologihjelpen.no («vi»).",
          "Vilkårene gjelder selskapet som registrerer seg på Tenant Access («dere») og alle som logger inn i det. Den som registrerer selskapet, godtar dem på vegne av selskapet og bekrefter at hen har lov til det.",
        ],
      },
      {
        title: "2. Tjenesten",
        paragraphs: [
          "Tenant Access lar folkene deres logge inn med Google eller Microsoft, bestemmer hvem som kan åpne appene dere kobler til, fører en revisjonslogg og tilbyr Spør og tilkoblinger for KI-assistenter.",
          "Vi kan endre, legge til eller fjerne funksjoner. Hvis en endring tar bort noe planen deres inneholder, sier vi fra til eieren på e-post minst 30 dager før.",
        ],
      },
      {
        title: "3. Kontoen deres",
        paragraphs: [
          "Dere bestemmer hvem som blir med i selskapet, hvem som er administrator og hvilke apper hver person kan åpne. Administratorer handler for selskapet, og dere er ansvarlige for det de gjør i Tenant Access.",
          "Hold Google- og Microsoft-kontoene som brukes til innlogging, sikre, og slå av folk når de slutter.",
        ],
      },
      {
        title: "4. KI-assistenter og tilkoblinger",
        paragraphs: [
          "En administrator kan koble til en KI-assistent, som Claude, ChatGPT eller Codex, gjennom MCP-serveren vår eller en KI-verktøynøkkel. Assistenten handler da som den administratoren, bare i det selskapet og med tilgangen administratoren valgte: bare lesing, eller lesing og skriving.",
          "Dere er ansvarlige for det dere ber assistenten gjøre, og for handlingene dere godkjenner, som å deaktivere en person. Hvert verktøykall lagres i revisjonsloggen, og en administrator kan fjerne tilgangen når som helst under KI-verktøy.",
          "KI-assistenten er en egen tjeneste som drives av sin egen leverandør. Det dere sender til den, og det den får fra Tenant Access for å svare dere, håndteres etter den leverandørens vilkår og personvernerklæring, ikke våre.",
        ],
      },
      {
        title: "5. Akseptabel bruk",
        paragraphs: [
          "Ikke bruk Tenant Access til å bryte loven eller andres rettigheter, til å komme inn i et selskap eller en app dere ikke har rett til, til å teste eller angripe sikkerheten uten skriftlig tillatelse fra oss, eller til å gi den tung eller automatisert last utover vanlig bruk.",
          "Vi kan stenge et selskap eller en person som bryter dette punktet, og vi sier fra til eieren om hvorfor, med mindre loven hindrer oss.",
        ],
      },
      {
        title: "6. Planer og betaling",
        paragraphs: [
          "Gratisplanen koster ingenting. Betalte planer har én pris per selskap i norske kroner, vist under priser på tenantaccess.me, og betales på forskudd med kort eller Vipps gjennom Stripe, månedlig eller årlig.",
          "Dere kan si opp når som helst under Fakturering. Planen varer da ut perioden dere har betalt for, og selskapet går over til gratisplanen. Vi refunderer ikke resten av en periode, med mindre loven krever det.",
          "Vi varsler minst 30 dager før på e-post hvis vi endrer prisen på en plan dere har.",
        ],
      },
      {
        title: "7. Dataene deres",
        paragraphs: [
          "Selskapets data tilhører dere. Vi behandler personopplysninger bare slik databehandleravtalen og personvernsiden beskriver.",
          "Eieren kan eksportere revisjonsloggen som CSV og slette selskapet når som helst under Organisasjon.",
        ],
      },
      {
        title: "8. Tilgjengelighet",
        paragraphs: [
          "Vi jobber for at Tenant Access skal være oppe og sikker, men vi lover ikke at den alltid er tilgjengelig eller uten feil. Den kjører på drift som kan bruke opptil 30 sekunder på å våkne etter en stille periode, og den kan være nede for vedlikehold.",
        ],
      },
      {
        title: "9. Ansvar",
        paragraphs: [
          "Tenant Access leveres som den er. Så langt loven tillater, er vi ikke ansvarlige for indirekte tap, som tapt fortjeneste eller tapte data, og vårt samlede ansvar i et år er begrenset til det dere har betalt oss de siste 12 månedene før kravet.",
          "Ingenting i vilkårene begrenser ansvar som ikke kan begrenses etter norsk rett, som ved grov uaktsomhet eller forsett.",
        ],
      },
      {
        title: "10. Avslutning",
        paragraphs: [
          "Dere kan slutte å bruke Tenant Access når som helst ved å slette selskapet. Vi kan avslutte vilkårene med 30 dagers varsel på e-post til eieren, eller med en gang hvis dere bryter dem alvorlig.",
        ],
      },
      {
        title: "11. Endringer og lovvalg",
        paragraphs: [
          "Vi kan oppdatere vilkårene. Ved endringer som betyr noe, sier vi fra til eieren på e-post minst 30 dager før de gjelder.",
          "Norsk rett gjelder, og tvister hører under norske domstoler. Hvis den engelske og den norske versjonen er ulike, gjelder den norske.",
        ],
      },
    ],
  },
};

export default function TermsPage() {
  const { lang } = useLang();
  const c = TERMS_COPY[lang];

  return (
    <main className="legal">
      <header className="legal-top">
        <a className="brand legal-brand" href={pagePath("home", lang)}>
          <BrandMark size={28} />
          <span className="brand-name">Tenant Access</span>
        </a>
        <LanguageToggle />
      </header>

      <article className="legal-body" lang={lang === "no" ? "nb" : "en"}>
        <h1>{c.title}</h1>
        <p className="legal-lead">{c.lead}</p>
        <p className="hint">{c.version}</p>

        {c.sections.map((section) => (
          <section key={section.title}>
            <h2>{section.title}</h2>
            {section.paragraphs.map((text) => (
              <p key={text}>{text}</p>
            ))}
          </section>
        ))}

        <p className="legal-back">
          <a href={pagePath("privacy", lang)}>{c.privacyLink}</a>
          {" · "}
          <a href={pagePath("dpa", lang)}>{c.dpaLink}</a>
          {" · "}
          <a href={pagePath("home", lang)}>{c.back}</a>
        </p>
      </article>
    </main>
  );
}
