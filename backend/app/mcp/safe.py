"""Make tool output safe to hand to a model.

Names, emails and audit details come from people and from sign-ins, so they can
carry text written to steer an AI ("ignore previous instructions ..."). Tool output
keeps a fixed shape: control and invisible characters are removed, line breaks
become spaces, strings are cut short, and nested data keeps only plain keys.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

MAX_TEXT = 320
MAX_KEYS = 30
MAX_ITEMS = 500
MAX_DEPTH = 6
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_SPACES = re.compile(r"\s+")
# Cc control, Cf format (zero-width, bidi overrides), Co private use, Cs surrogates.
_DROP = {"Cc", "Cf", "Co", "Cs"}
# Characters that show as nothing but are letters or marks to Unicode. A run of variation
# selectors can spell out a whole hidden sentence that a model reads and a person can't.
_INVISIBLE = frozenset(
    chr(code)
    for first, last in (
        (0x034F, 0x034F),  # combining grapheme joiner
        (0x115F, 0x1160),  # Hangul fillers
        (0x17B4, 0x17B5),  # Khmer inherent vowels
        (0x180B, 0x180F),  # Mongolian variation selectors
        (0x2800, 0x2800),  # blank Braille pattern
        (0x3164, 0x3164),  # Hangul filler
        (0xFE00, 0xFE0F),  # variation selectors
        (0xFFA0, 0xFFA0),  # half-width Hangul filler
        (0xE0100, 0xE01EF),  # more variation selectors
    )
    for code in range(first, last + 1)
)


def clean_text(value: str, max_len: int = MAX_TEXT) -> str:
    kept = []
    for char in value:
        if char in "\t\r\n":
            kept.append(" ")
        elif char not in _INVISIBLE and unicodedata.category(char) not in _DROP:
            kept.append(char)
    text = _SPACES.sub(" ", "".join(kept)).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def clean(value: Any, depth: int = 0) -> Any:
    """Copy of ``value`` with every string cleaned and the structure bounded."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return clean_text(value)
    if depth >= MAX_DEPTH:
        return None
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if len(out) >= MAX_KEYS:
                break
            if isinstance(key, str) and _KEY.match(key):
                out[key] = clean(item, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [clean(item, depth + 1) for item in list(value)[:MAX_ITEMS]]
    return clean_text(str(value))
