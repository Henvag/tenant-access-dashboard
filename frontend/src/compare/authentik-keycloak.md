authentik and Keycloak are open source identity providers that you run on your own server. Tenant Access is a hosted service with far fewer features. Which one fits depends mostly on who will look after it.

**In short:** if someone on the team is happy to run and update an identity server, authentik or Keycloak gives you more control and keeps everything on your own machines. If nobody wants that job, Tenant Access does the common part for you.

## Side by side

| | Tenant Access | authentik | Keycloak |
| --- | --- | --- | --- |
| Who runs it | We do | You do. There is no hosted version from authentik | You do |
| What it needs | Nothing to install | A server with at least 2 CPU cores and 2 GB of memory | A server, a database, HTTPS and usually a reverse proxy in production |
| Price | Free up to 10 people and 3 apps. 99 kr a month up to 50 people, 249 kr a month up to 250, for the whole company | Free. Enterprise is $5 per user a month | Free |
| Open source | No. The code is public to read, but it is only offered as a hosted service | Yes, with paid enterprise features | Yes |
| Protocols | OpenID Connect and SAML. Account creation (SCIM) for Slack only | OpenID Connect, SAML, LDAP, SCIM, RADIUS, proxy and more | OpenID Connect, SAML, and LDAP as a source of users |
| Where accounts live | In your Google or Microsoft accounts. No new passwords | In authentik, or from another source such as Google | In Keycloak, or from another source such as Google |
| Where data is stored | In Frankfurt, Germany | Where you choose | Where you choose |

## Pick authentik or Keycloak when

- Your data has to stay on your own servers or in Norway.
- You need LDAP, RADIUS, or your own sign-in pages and flows.
- Some of your tools have no single sign-on. authentik can put a proxy in front of them.
- You have more than 250 people, or developers who need an identity provider for a product of their own.

## Pick Tenant Access when

- Nobody wants to update, back up and watch one more server. If the identity server is down, people can't sign in to anything behind it.
- Everyone already has a Google or Microsoft work account.
- The person setting it up hasn't worked with identity systems before.
- An IT firm looks after several small companies and doesn't want one identity server per customer.

## Moving later

Both sides use OpenID Connect and SAML, so changing means entering a new address, client id and secret in each tool, and checking that people keep the accounts they already have there.

Details about the others are from [authentik's pricing page](https://goauthentik.io/pricing/), [authentik's installation guide](https://docs.goauthentik.io/install-config/install/docker-compose/) and [Keycloak's production guide](https://www.keycloak.org/server/configuration-production), checked on 22 December 2026.
