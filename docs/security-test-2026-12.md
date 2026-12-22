# Security test, 22 December 2026

A second, deeper test of Tenant Access, after [the one in November](security-test-2026-11.md).
It ran on a local copy: Postgres with the same restricted app role as production, two
made-up companies and no real data. Nothing was sent to the live site or its database.

November looked at whether one company can reach another. This time the questions were:
what happens when many requests arrive at the same moment, when a cookie or key is copied,
and when the input is nonsense.

## What was tested

- **Races.** Limits, single-use codes and refresh tokens, with 8 to 20 requests at once.
- **Copied credentials.** A session cookie used after sign-out, a refresh token used after
  it was replaced, an access token used after the person lost access to the app.
- **Odd input.** Null characters, very deep JSON, very long paths, wrong types and
  characters outside ASCII, on every public endpoint and the main signed-in ones.
- **SAML requests.** Outside files, entity bombs and other encodings.
- **Hidden text to AI models.** Invisible characters in names.
- **Browser rules.** The new Content-Security-Policy with injected scripts, foreign
  origins (CORS), a false Host header, path traversal.

## Fixed

| Severity | Finding | Fix |
| --- | --- | --- |
| Medium | Signing out only removed the cookie from that browser. A copy of it kept working. | The server remembers signed-out sessions (`ended_sessions`, only a hash, for 12 hours) and refuses every copy. |
| Medium | The 12 hour limit started again whenever the cookie was rewritten, for example by an app sign-in, so a session could be kept alive for as long as someone wished. | The limit counts from the sign-in itself. |
| Medium | A refresh token for an AI tool that had already been used was refused, but nothing else happened. If it was stolen, the thief or the owner could carry on unnoticed. Several requests with the same one at the same moment also got an answer each. | One request wins. An old refresh token that comes back more than a minute later ends the whole connection and is written in the audit log. |
| Low | Requests sent at the same moment could pass a limit: 5 apps where 3 are allowed, 20 AI tools where 10 are, 8 outside admins where 3 are. | The company's row is locked while its limit is checked. |
| Low | An app could still read a person's name, email and role from `/oauth/userinfo` for up to an hour after the person lost access or the app was switched off. | Access is checked on each call. |
| Low | Invisible characters other than the ones known in November reached AI models through names, so text no person can see could carry instructions. | They are removed too (`app/mcp/safe.py`). |
| Low | A SAML request in UTF-16 passed the check that refuses document types. No file could be read and no entity bomb worked. | The check now looks at the parsed document. |
| Low | Null characters, very deep JSON and similar gave a server error (500). An app sign-in with a strange PKCE value also left its code usable. | They get a 400 or 404, and the code is used up. |

Each fix has a test, most of them in `backend/tests/test_hardening.py`.

The same day the open items from November were closed: a full Content-Security-Policy, a
warning for unknown AI tools, company invite links that last 30 days, and SVG logos rebuilt
from a list of allowed parts.

## Checked and fine

A sign-in code used eight times at once gives one token. Other sites get no CORS access. A
false Host header is not used in links. Outside files and entity bombs in SAML are refused.
Injected scripts do not run. Path traversal gives 404.

## Left as is

- **Sign-out is a plain link,** so another site can sign a person out. Only an annoyance.
- **Registered AI clients (`mcp_clients`) are never deleted.** Removing one could end a
  working connection. Registration is limited to 20 an hour per address.
- **Inline styles are allowed** by the Content-Security-Policy. The interface uses them,
  and they cannot run code.
- **Load test.** Still not done. It needs a separate, paid Render service.
