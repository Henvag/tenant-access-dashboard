import pytest

from app.auth.identity import LoginError, workspace_domain_from_claims
from app.domain import normalize_workspace_domain


def test_normalizes_gmail_and_googlemail():
    assert normalize_workspace_domain("Gmail.COM") == "gmail.com"
    assert normalize_workspace_domain("googlemail.com") == "gmail.com"


def test_normalizes_microsoft_consumer_aliases():
    assert normalize_workspace_domain("Hotmail.com") == "outlook.com"
    assert normalize_workspace_domain("live.com") == "outlook.com"


def test_rejects_urls():
    with pytest.raises(ValueError, match="domain_url"):
        normalize_workspace_domain("https://acme.com")


def test_rejects_invalid_domain():
    with pytest.raises(ValueError, match="domain_invalid"):
        normalize_workspace_domain("not a domain")


def test_claims_prefer_hosted_domain():
    assert workspace_domain_from_claims("ada@acme.com", "acme.com") == "acme.com"


def test_claims_reject_hd_mismatch():
    with pytest.raises(LoginError) as exc:
        workspace_domain_from_claims("ada@acme.com", "other.com")
    assert exc.value.code == "domain_mismatch"


def test_consumer_mailboxes_get_a_private_workspace_key():
    assert workspace_domain_from_claims("Ada@Gmail.com", None) == "ada@gmail.com"
    assert workspace_domain_from_claims("ada@googlemail.com", None) == "ada@gmail.com"
    assert workspace_domain_from_claims("bob@hotmail.com", None) == "bob@outlook.com"
    assert workspace_domain_from_claims("bob@acme.com", None) == "acme.com"


@pytest.mark.parametrize(
    "email",
    ["kari@hotmail.no", "ola@live.no", "per@yahoo.no", "a@outlook.dk", "b@yahoo.co.uk", "c@gmx.de", "d@online.no", "e@icloud.com", "f@proton.me"],
)
def test_more_consumer_mailboxes_get_a_private_workspace(email):
    # Otherwise the first hotmail.no user could register "hotmail.no" as a company
    # and every other hotmail.no user would sign in to it.
    assert workspace_domain_from_claims(email, None) == email


@pytest.mark.parametrize("email,domain", [("ada@live-nation.no", "live-nation.no"), ("ada@yahoo.acme.no", "yahoo.acme.no"), ("ada@liveit.no", "liveit.no")])
def test_company_domains_that_look_similar_stay_companies(email, domain):
    assert workspace_domain_from_claims(email, None) == domain
