import re

_DOMAIN_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$"
)


def normalize_workspace_domain(raw: str) -> str:
    domain = raw.strip().lower()
    if domain.startswith("@"):
        domain = domain[1:]
    if domain.startswith("http://") or domain.startswith("https://"):
        raise ValueError("domain_url")
    if "/" in domain or " " in domain:
        raise ValueError("domain_invalid")
    if not _DOMAIN_RE.match(domain):
        raise ValueError("domain_invalid")
    if domain == "googlemail.com":
        return "gmail.com"
    # Personal Microsoft account aliases → one demo domain.
    if domain in {"hotmail.com", "live.com", "msn.com"}:
        return "outlook.com"
    return domain


# Shared mailbox providers. Nobody owns these domains on behalf of a company,
# so each person on them gets a private workspace keyed by their full address.
# Missing one here means the first person on it could register it as "their"
# company and everyone else on that provider would sign in to it.
CONSUMER_DOMAINS = frozenset(
    {
        "gmail.com",
        "outlook.com",
        "yahoo.com",
        "ymail.com",
        "rocketmail.com",
        "icloud.com",
        "me.com",
        "mac.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
        "protonmail.ch",
        "pm.me",
        "tutanota.com",
        "tuta.io",
        "gmx.com",
        "gmx.net",
        "gmx.de",
        "web.de",
        "mail.com",
        "email.com",
        "zohomail.com",
        "yandex.com",
        "yandex.ru",
        "mail.ru",
        "hey.com",
        "fastmail.com",
        "qq.com",
        "163.com",
        # Norwegian and Nordic providers.
        "online.no",
        "start.no",
        "getmail.no",
        "broadpark.no",
        "frisurf.no",
        "c2i.net",
        "chello.no",
        "lyse.net",
        "altibox.no",
        "tele2.no",
        "ebnett.no",
        "telia.com",
        "telia.no",
        "spray.se",
        "jubii.dk",
    }
)

# Providers with an address on many country domains: hotmail.no, live.se, yahoo.co.uk ...
_CONSUMER_BRANDS = frozenset(
    {"hotmail", "live", "outlook", "msn", "windowslive", "passport", "yahoo", "gmx", "aol", "yandex"}
)


def is_consumer_domain(domain: str) -> bool:
    domain = domain.lower()
    if domain in CONSUMER_DOMAINS:
        return True
    brand, _, rest = domain.partition(".")
    # brand.tld or brand.co.tld / brand.com.tld, not brand.acme.no.
    if brand in _CONSUMER_BRANDS and rest:
        parts = rest.split(".")
        return len(parts) == 1 or (len(parts) == 2 and parts[0] in {"co", "com"})
    return False


MAX_WORKSPACE_KEY = 253


def is_personal_workspace(workspace_key: str) -> bool:
    return "@" in workspace_key


def workspace_key_for_email(email: str) -> str:
    """Company domain for work email, the whole address for consumer mailboxes."""
    local, _, raw_domain = email.strip().lower().rpartition("@")
    if not local or not raw_domain:
        raise ValueError("email_invalid")
    domain = normalize_workspace_domain(raw_domain)
    if not is_consumer_domain(domain):
        return domain
    key = f"{local}@{domain}"
    if len(key) > MAX_WORKSPACE_KEY:
        raise ValueError("email_too_long")
    return key
