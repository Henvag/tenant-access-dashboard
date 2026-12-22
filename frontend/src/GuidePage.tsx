import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import BrandMark from "./BrandMark";
import { GuideMatch, guidePath } from "./guides";
import { pagePath } from "./routes";

/** One guide or comparison, or the list of them when guide is null. Each collection is
 * written in one language only. */
export default function GuidePage({ collection, guide }: GuideMatch) {
  const home = pagePath("home", collection.lang);
  return (
    <main className="legal">
      <header className="legal-top">
        <a className="brand legal-brand" href={home}>
          <BrandMark size={28} />
          <span className="brand-name">Tenant Access</span>
        </a>
      </header>

      <article className="legal-body guide" lang={collection.lang === "no" ? "nb" : "en"}>
        {guide ? (
          <>
            <p className="guide-crumb">
              <a href={collection.path}>{collection.title}</a>
            </p>
            <h1>{guide.title}</h1>
            <ReactMarkdown
              remarkPlugins={[remarkGfm]}
              components={{
                a: ({ href, children }) =>
                  href && /^https?:/.test(href) ? (
                    <a href={href} target="_blank" rel="noopener noreferrer">
                      {children}
                    </a>
                  ) : (
                    <a href={href}>{children}</a>
                  ),
                // Wide tables scroll on their own instead of the whole page.
                table: ({ children }) => (
                  <div className="guide-table">
                    <table>{children}</table>
                  </div>
                ),
              }}
            >
              {guide.body}
            </ReactMarkdown>
          </>
        ) : (
          <>
            <h1>{collection.title}</h1>
            <p className="legal-lead">{collection.description}</p>
            <ul className="guide-list">
              {collection.guides.map((g) => (
                <li key={g.slug}>
                  <a href={guidePath({ collection, guide: g })}>{g.title}</a>
                  <p>{g.description}</p>
                </li>
              ))}
            </ul>
          </>
        )}
        <p className="legal-back">
          <a href={home}>{collection.back}</a>
        </p>
      </article>
    </main>
  );
}
