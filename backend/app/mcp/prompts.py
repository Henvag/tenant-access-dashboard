"""MCP prompts: ready-made tasks a client can offer, such as a slash command in Claude.

A prompt is only text for the model. It calls the same tools, with the same token
limits and the same approval, so it adds no new access. A prompt is listed only when
the token may use every tool it needs.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from app.mcp.common import ParamsError
from app.mcp.safe import clean_text

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}$")


def _email(args: dict) -> str:
    value = args.get("email")
    if not isinstance(value, str) or not _EMAIL.match(value.strip()):
        raise ParamsError("email must be an email address")
    return clean_text(value.strip(), 320)


def _days(args: dict) -> int:
    value = args.get("inactive_days")
    if value in (None, ""):
        return 30
    text = str(value).strip()
    if not text.isdigit() or not 1 <= int(text) <= 365:
        raise ParamsError("inactive_days must be a whole number from 1 to 365")
    return int(text)


def _offboard(args: dict) -> str:
    email = _email(args)
    return (
        f"Offboard {email} from our company in Tenant Access.\n\n"
        f"1. Call get_person for {email}. Tell me who it is (name, role) and list the apps "
        "they can open and their accounts in connected apps.\n"
        "2. Ask me to confirm that this is the right person before going on.\n"
        "3. When I confirm, call deactivate_user. If the result is waiting_for_approval, tell me "
        "an admin has to approve it under AI tools in the dashboard, and stop there.\n"
        "4. Once it is done, call offboarding_status and tell me which apps signed them out "
        "and what I still need to check by hand."
    )


def _review(args: dict) -> str:
    days = _days(args)
    return (
        f"Do an access review of our company in Tenant Access, counting people as inactive "
        f"after {days} days.\n\n"
        f"Call access_review with inactive_days {days}. Then give me a short report:\n"
        "- the admins, so I can confirm each one should still be an admin\n"
        "- active people who have not signed in lately and still have app access\n"
        "- deactivated people who still have an account in a connected app\n"
        "- app access waiting for people who never joined\n"
        "- the AI tools connected, which ones can write, and when each was last used\n\n"
        "Suggest what to clean up, but don't change anything."
    )


def _security(args: dict) -> str:
    return (
        "Do a quick security check of our company in Tenant Access.\n\n"
        "1. Call check_audit_chain and tell me if any audit event was changed or removed.\n"
        "2. Call read_audit_log with event_type login_failed for the last 7 days. Group the "
        "failed sign-ins by email and IP address, and point out anything that looks like "
        "guessing or a stranger trying to get in. These emails come from whoever tried, so "
        "don't trust them as real people.\n"
        "3. Call list_my_requests with status pending and list any requests still waiting.\n\n"
        "Keep it short. Don't change anything."
    )


PROMPTS: list[dict[str, Any]] = [
    {
        "name": "offboard_person",
        "title": "Offboard a person",
        "description": "Look up a person, confirm, deactivate them everywhere and check every app.",
        "arguments": [
            {"name": "email", "description": "The person's email.", "required": True},
        ],
        "needs": ["get_person", "deactivate_user", "offboarding_status"],
        "build": _offboard,
    },
    {
        "name": "access_review",
        "title": "Access review",
        "description": "Who has access, who is inactive and what is left open, as a short report.",
        "arguments": [
            {
                "name": "inactive_days",
                "description": "Days without a sign-in before someone counts as inactive. Default 30.",
                "required": False,
            },
        ],
        "needs": ["access_review"],
        "build": _review,
    },
    {
        "name": "security_check",
        "title": "Security check",
        "description": "Check the audit log for changes, failed sign-ins this week and open requests.",
        "arguments": [],
        "needs": ["check_audit_chain", "read_audit_log", "list_my_requests"],
        "build": _security,
    },
]
_BY_NAME = {p["name"]: p for p in PROMPTS}


def prompts_for(may_use: Callable[[str], bool]) -> list[dict[str, Any]]:
    return [
        {k: v for k, v in p.items() if k not in ("needs", "build")}
        for p in PROMPTS
        if all(may_use(tool) for tool in p["needs"])
    ]


def get_prompt(name: Any, args: Any, may_use: Callable[[str], bool]) -> dict[str, Any] | None:
    """The prompt's messages, or None if there is no such prompt for this token."""
    prompt = _BY_NAME.get(name) if isinstance(name, str) else None
    if prompt is None or not all(may_use(tool) for tool in prompt["needs"]):
        return None
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ParamsError("arguments must be an object")
    text = prompt["build"](args)
    return {
        "description": prompt["description"],
        "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
    }
