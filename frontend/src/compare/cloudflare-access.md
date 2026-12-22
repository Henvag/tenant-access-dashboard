Tenant Access and Cloudflare Access both decide who may open the tools a company hosts itself. They do it in different places, and for many small teams Cloudflare Access is the better pick.

**In short:** Cloudflare Access puts a gate in front of the tool, so strangers never reach it. Tenant Access is the sign-in inside the tool, so the tool knows who the person is and which role they have, and an admin manages people and apps in one plain dashboard.

## Side by side

| | Tenant Access | Cloudflare Access |
| --- | --- | --- |
| How it works | The tool sends people to Tenant Access to sign in, with OpenID Connect or SAML | Cloudflare checks people before their request reaches the tool. It can also be the sign-in for tools with OpenID Connect or SAML |
| Tools without single sign-on | Not supported | Supported |
| Your domain | Can be anywhere | Must be active on Cloudflare to protect a tool you host |
| People sign in with | Google or Microsoft | Many identity providers |
| Price | Free up to 10 people and 3 apps. 99 kr a month up to 50 people, 249 kr a month up to 250, for the whole company | Free up to 50 users. After that $7 per user a month |
| Log history | 14, 90 or 365 days, depending on the plan | Up to 24 hours on Free, up to 30 days on pay-as-you-go |
| Language | English and Norwegian | No Norwegian dashboard that we know of |

## Pick Cloudflare Access when

- You have fewer than 50 people and your domain is already on Cloudflare. It costs nothing and it is well proven.
- One of your tools has no single sign-on, or you don't want its login page open to the internet.
- You want rules about devices, countries or networks. Tenant Access has none of those.

## Pick Tenant Access when

- Your tools already support OpenID Connect or SAML, and you want people, apps and access rules in one place that is easy to read for someone who isn't a network admin.
- You want to see who signed in, and who was refused, further back than a day without paying per user.
- You want one switch when someone leaves. Tenant Access refuses their next sign-in everywhere, and can also sign them out of Grafana or switch off their account in Outline, Gitea and Slack.
- An IT firm looks after several small companies and wants to switch between them with one sign-in.

## Using both

They don't exclude each other. Cloudflare Access can keep strangers away from the address, while Tenant Access handles the sign-in and the role inside the tool. People then pass two checks, so it is mostly worth it for tools with sensitive data.

Cloudflare's prices and limits are from [Cloudflare's plan page](https://www.cloudflare.com/plans/sase-zero-trust.md) and [its setup documentation](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/), checked on 22 December 2026.
