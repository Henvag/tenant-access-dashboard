If your company uses Microsoft 365, you already have Microsoft Entra ID Free. It can sign people in to other tools too, so the fair question is whether you need anything more.

**In short:** with one to three tools and everyone on Microsoft 365, connect the tools straight to Entra ID and skip Tenant Access. Tenant Access starts to help when you have more tools, a mix of Google and Microsoft accounts, or an admin who doesn't want to work in the Entra admin center.

## Side by side

| | Tenant Access | Microsoft Entra ID Free |
| --- | --- | --- |
| Price | Free up to 10 people and 3 apps. 99 kr a month up to 50 people, 249 kr a month up to 250, for the whole company | Included with Microsoft 365 |
| Single sign-on | OpenID Connect and SAML | OpenID Connect, SAML and more, with no limit on the number of apps |
| People sign in with | Google or Microsoft | Microsoft accounts, and invited guests |
| Who may open an app | Everyone, admins only, or picked people | Everyone or picked people. Giving access to a whole group needs Entra ID P1 |
| Sign-in history | 14, 90 or 365 days, depending on the plan | 7 days. 30 days with P1 |
| When someone leaves | Next sign-in is refused, and Tenant Access can also sign them out of Grafana or switch off their account in Outline, Gitea and Slack | Blocking the account stops new sign-ins. Accounts inside each tool are handled app by app |
| Two-step sign-in | Whatever your Google or Microsoft account requires | Included, with Microsoft's security defaults |

## Pick Entra ID when

- Everyone has a Microsoft 365 account and you run only a few tools. We have written [a guide to connecting Grafana directly to Microsoft 365](/no/guider/grafana-innlogging-microsoft-365) (in Norwegian).
- You have Microsoft 365 Business Premium. It includes Entra ID P1, which adds group access and Conditional Access.
- You need rules about devices or locations.

## Pick Tenant Access when

- Some people use Google and others Microsoft, and they need the same tools.
- You want the list of people, apps and refused sign-ins on one page, in English or Norwegian.
- You want longer sign-in history without buying a licence for every person.
- An IT firm looks after your tools and shouldn't need an admin role in your Microsoft 365.

## Using both

This is the normal setup. Your people keep signing in with their Microsoft accounts, and Tenant Access sits between those accounts and your tools. When someone leaves, block the account in Microsoft 365 as well as in Tenant Access.

Microsoft's details are from its pages on [licensing](https://learn.microsoft.com/en-us/entra/fundamentals/licensing), [access to applications](https://learn.microsoft.com/entra/identity/enterprise-apps/what-is-access-management) and [log retention](https://learn.microsoft.com/en-us/entra/identity/monitoring-health/reference-reports-data-retention), checked on 22 December 2026.
