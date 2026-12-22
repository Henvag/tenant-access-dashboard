"""Company logos: the bytes decide the type, and an SVG is rebuilt from allowed parts."""

import base64

import pytest

from app.logo import LogoError, accept_logo, clean_svg

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20
NS = 'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'


def _svg(inner: str, attrs: str = "") -> bytes:
    return f'<svg {NS} viewBox="0 0 10 10" {attrs}>{inner}<path d="M0 0h1"/></svg>'.encode()


def _code(data: bytes) -> str:
    with pytest.raises(LogoError) as error:
        accept_logo(data)
    return str(error.value)


def test_type_comes_from_the_bytes() -> None:
    assert accept_logo(PNG)[0] == "image/png"
    assert accept_logo(b"\xff\xd8\xff\xe0rest")[0] == "image/jpeg"
    assert accept_logo(b"RIFF\x10\0\0\0WEBPVP8 ")[0] == "image/webp"
    assert accept_logo(_svg(""))[0] == "image/svg+xml"
    assert _code(b"GIF89a") == "logo_type"
    assert _code(b"<html><body>hi</body></html>") == "logo_svg"
    assert _code(b"") == "logo_too_large"
    assert _code(PNG + b"0" * 200_000) == "logo_too_large"


@pytest.mark.parametrize(
    "inner, attrs",
    [
        ("<script>alert(1)</script>", ""),
        ("<SCRIPT>alert(1)</SCRIPT>", ""),
        ('<x:script xmlns:x="http://www.w3.org/2000/svg">alert(1)</x:script>', ""),
        ("", 'onload="alert(1)"'),
        ('<rect width="1" height="1" onclick="alert(1)"/>', ""),
        ('<a href="javascript:alert(1)"><rect width="1" height="1"/></a>', ""),
        ('<a xlink:href="java&#x0A;script:alert(1)"><rect/></a>', ""),
        ('<use xlink:href="https://evil.example/x.svg#a"/>', ""),
        ('<use href="data:image/svg+xml;base64,PHN2Zz4=#x"/>', ""),
        ('<image href="https://evil.example/pixel.png"/>', ""),
        ('<image href="data:image/svg+xml;base64,PHN2Zz4="/>', ""),
        ('<image href="data:image/png;base64,PHNjcmlwdD5hbGVydDwvc2NyaXB0Pg=="/>', ""),
        ('<foreignObject><body xmlns="http://www.w3.org/1999/xhtml"><iframe src="//evil.example"/></body></foreignObject>', ""),
        ('<animate attributeName="href" to="javascript:alert(1)"/><set attributeName="onload" to="alert(1)"/>', ""),
        ('<rect fill="url(https://evil.example/a)"/>', ""),
        ('<rect style="fill:u\\72l(https://evil.example)"/>', ""),
        ("<!--<script>--><?xml-stylesheet href='https://evil.example/a.css'?>", ""),
    ],
)
def test_active_parts_are_left_out(inner: str, attrs: str) -> None:
    out = clean_svg(_svg(inner, attrs)).decode().lower()
    for bad in ("script", "alert", "onload", "onclick", "evil.example", "foreignobject",
                "iframe", "animate", "<a", "<?xml-", "<!--", "data:image/svg"):
        assert bad not in out, out
    assert 'd="m0 0h1"' in out


@pytest.mark.parametrize(
    "data",
    [
        b'<!DOCTYPE svg [<!ENTITY x "boom">]><svg xmlns="http://www.w3.org/2000/svg"><text>&x;</text></svg>',
        '<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg xmlns="http://www.w3.org/2000/svg"><text>&x;</text></svg>'.encode("utf-16"),
        _svg("<style>@import url(https://evil.example/a.css);</style>"),
        _svg("<style>rect{background:u\\72l(//evil.example)}</style>"),
        b"<svg",
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>',
        ('<svg xmlns="http://www.w3.org/2000/svg">' + "<g>" * 100 + "</g>" * 100 + "</svg>").encode(),
    ],
)
def test_unreadable_or_hostile_files_are_refused(data: bytes) -> None:
    assert _code(data) == "logo_svg"


def test_ordinary_exports_survive() -> None:
    png = base64.b64encode(PNG).decode()
    source = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">
<svg {NS} xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" inkscape:version="1.3" viewBox="0 0 64 64">
<metadata>made with Inkscape</metadata>
<defs><style>.a{{fill:url(#g);stroke:#0a6455}}</style>
<linearGradient id="g" xlink:href="#h"><stop offset="0" stop-color="#fff"/></linearGradient></defs>
<g transform="translate(1 2)"><path class="a" d="M1 1L2 2Z" fill-rule="evenodd"/>
<text x="1">Fjord <tspan>AS</tspan> Æ</text><use xlink:href="#g"/>
<image width="4" height="4" xlink:href="data:image/png;base64,{png}"/></g></svg>""".encode()
    media, out = accept_logo(source)
    text = out.decode()
    assert media == "image/svg+xml"
    for part in ("fill:url(#g)", "linearGradient", 'href="#h"', "stop-color", "translate(1 2)",
                 "Fjord <tspan>AS</tspan> Æ", 'href="#g"', f"base64,{png}", 'fill-rule="evenodd"'):
        assert part in text, part
    assert "inkscape" not in text and "metadata" not in text
    # Cleaning twice changes nothing: it runs again when the logo is served.
    assert clean_svg(out) == out
