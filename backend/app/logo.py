"""What a company logo may be.

The file's own bytes decide its type, never the name or type the browser sent. An SVG is
a document that can carry scripts, links and outside images, so it is rebuilt from a short
list of drawing elements and attributes; everything else is left out. It is rebuilt again
when it is served, so a logo stored before a rule was added follows the rule too.
"""

from __future__ import annotations

import base64
import binascii
import re

from lxml import etree

MAX_LOGO_BYTES = 200_000
SVG = "image/svg+xml"
_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_MAX_DEPTH = 40

_ELEMENTS = frozenset(
    """svg g defs symbol use title desc path rect circle ellipse line polyline polygon
    text tspan linearGradient radialGradient stop clipPath mask pattern image style
    filter feBlend feColorMatrix feComposite feFlood feGaussianBlur feMerge feMergeNode
    feMorphology feOffset feDropShadow""".split()
)
_ATTRIBUTES = frozenset(
    """id class style transform version viewBox preserveAspectRatio width height x y x1 y1
    x2 y2 cx cy r rx ry fx fy fr d points pathLength dx dy rotate textLength lengthAdjust
    offset gradientUnits gradientTransform spreadMethod patternUnits patternContentUnits
    patternTransform clipPathUnits maskUnits maskContentUnits filterUnits primitiveUnits
    in in2 result mode operator k1 k2 k3 k4 stdDeviation values type radius
    fill fill-opacity fill-rule stroke stroke-width stroke-opacity stroke-linecap
    stroke-linejoin stroke-miterlimit stroke-dasharray stroke-dashoffset opacity color
    display visibility overflow clip-path clip-rule mask filter flood-color flood-opacity
    stop-color stop-opacity color-interpolation-filters mix-blend-mode paint-order
    vector-effect shape-rendering text-rendering image-rendering font-family font-size
    font-weight font-style letter-spacing word-spacing text-anchor dominant-baseline
    alignment-baseline baseline-shift""".split()
)
# url(...) may only point at something inside the same file.
_LOCAL_URL = re.compile(r"""url\(\s*(['"]?)#[\w.:-]+\1\s*\)""", re.IGNORECASE)
_EMBEDDED = re.compile(r"data:image/(png|jpeg|jpg|webp);base64,([A-Za-z0-9+/=\s]+)\Z", re.IGNORECASE)


class LogoError(ValueError):
    """``str(error)`` is the code the dashboard shows a message for."""


def _raster_type(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _safe_css(value: str) -> bool:
    """No outside addresses, imports or old script hooks. A backslash can spell any of
    them with escapes, so CSS that needs one is refused."""
    rest = _LOCAL_URL.sub("", value).lower()
    return not any(
        bad in rest
        for bad in ("\\", "url", "image(", "image-set", "@import", "@font-face", "expression",
                    "javascript:", "behavior", "-moz-binding", "src(", "<")
    )


def _safe_href(tag: str, value: str) -> bool:
    value = value.strip()
    if tag == "image":
        match = _EMBEDDED.match(value)
        if match is None:
            return False
        try:
            return _raster_type(base64.b64decode(match.group(2))) is not None
        except (binascii.Error, ValueError):
            return False
    return re.fullmatch(r"#[\w.:-]+", value) is not None


def _copy(source: etree._Element, depth: int = 0) -> etree._Element | None:
    if depth > _MAX_DEPTH:
        raise LogoError("logo_svg")
    # Comments, processing instructions and entities have a function as their tag.
    if not isinstance(source.tag, str):
        return None
    name = etree.QName(source)
    if name.namespace != _SVG_NS or name.localname not in _ELEMENTS:
        return None
    tag = name.localname
    out = etree.Element(f"{{{_SVG_NS}}}{tag}", nsmap={None: _SVG_NS} if depth == 0 else None)
    for key, value in source.attrib.items():
        if key in ("href", _XLINK_HREF):
            if _safe_href(tag, value):
                out.set("href", value.strip())
        elif key == _XML_SPACE or (key in _ATTRIBUTES and _safe_css(value)):
            out.set(key, value)
    if tag == "style":
        css = "".join(source.itertext())
        if not _safe_css(css):
            raise LogoError("logo_svg")
        out.text = css
        return out
    if tag in ("text", "tspan", "title", "desc"):
        out.text = source.text
    for child in source:
        copied = _copy(child, depth + 1)
        if copied is not None:
            if tag in ("text", "tspan"):
                copied.tail = child.tail
            out.append(copied)
    return out


def clean_svg(data: bytes) -> bytes:
    """The same drawing with only allowed parts. ``LogoError`` if it can't be read safely."""
    # Entities can hide content or blow up in size. The usual DOCTYPE line without any is fine.
    if b"<!ENTITY" in data.upper():
        raise LogoError("logo_svg")
    parser = etree.XMLParser(
        resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False,
        remove_comments=True, remove_pis=True,
    )
    try:
        root = etree.fromstring(data, parser)
    except (etree.XMLSyntaxError, ValueError):
        raise LogoError("logo_svg") from None
    if root.getroottree().docinfo.internalDTD is not None and list(
        root.getroottree().docinfo.internalDTD.iterentities()
    ):
        raise LogoError("logo_svg")
    if root.tag != f"{{{_SVG_NS}}}svg":
        raise LogoError("logo_svg")
    out = _copy(root)
    if out is None or len(out) == 0:
        raise LogoError("logo_svg")
    return etree.tostring(out, encoding="utf-8", xml_declaration=False)


def accept_logo(data: bytes) -> tuple[str, bytes]:
    """Media type and the bytes to store."""
    if not data or len(data) > MAX_LOGO_BYTES:
        raise LogoError("logo_too_large")
    raster = _raster_type(data)
    if raster is not None:
        return raster, data
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    if not head.startswith(b"<") and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise LogoError("logo_type")
    return SVG, clean_svg(data)
