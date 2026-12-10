"""Small pieces shared by the MCP tools and prompts."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Europe/Oslo")


class ToolError(Exception):
    """A tool ran but could not do what was asked. Shown to the model, not a protocol error."""


class ParamsError(Exception):
    pass


def local_time(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(LOCAL_TZ).isoformat(timespec="seconds")


def str_arg(args: dict, name: str, *, required: bool = False, max_len: int = 320) -> str | None:
    value = args.get(name)
    if value is None:
        if required:
            raise ParamsError(f"{name} is required")
        return None
    if not isinstance(value, str):
        raise ParamsError(f"{name} must be a string")
    value = value.strip()
    if required and not value:
        raise ParamsError(f"{name} is required")
    return value[:max_len] or None


def int_arg(args: dict, name: str, *, default: int, low: int, high: int) -> int:
    value = args.get(name, default)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ParamsError(f"{name} must be a whole number from {low} to {high}")
    return value
