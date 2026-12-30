"""Every quote in a machine preset is found, word for word, in its source, wherever that source is on disk.

The presets (studioapi/library/*.json) cite sources as "URL 'quoted text'" in `source` strings, and as a
`source` URL beside a `says` string with "quoted text" in connections and probing entries. This test opens
the source file from a local cache of fetched pages and PDFs and checks each quote is in it. A quote with
"..." must have its pieces in that order.

The cache is not in the repo (maker pages and PDFs are not ours to ship). Point OTTERCNC_SOURCE_CACHE at it;
a file is named after its URL without the scheme and "www.", with "/" as "_" (as the source work saved them).
Without the variable the test skips. A quote whose source file is not in the cache is skipped by name and
listed by `python test_library_quotes.py` (with the counts), which also writes the list that
docs/machines/CONNECTIONS.md carries.

    OTTERCNC_SOURCE_CACHE=<dir> uv run python -m pytest -q test_library_quotes.py
    OTTERCNC_SOURCE_CACHE=<dir> uv run python test_library_quotes.py
"""
import html
import json
import os
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parent / "studioapi" / "library"
CACHE = os.environ.get("OTTERCNC_SOURCE_CACHE")
URL = re.compile(r"https?://[^\s;'\")]+")
# an opening quote follows a space, "(" or the start; an apostrophe between letters (Carbide's) is inside it
SQ = re.compile(r"(?<![A-Za-z0-9])'((?:[^']|(?<=[A-Za-z])'(?=[a-z]))+)'(?![A-Za-z])")
DQ = re.compile(r'"([^"]+)"')


def slug(url: str) -> str:
    u = re.sub(r"^https?://", "", url.rstrip(".,"))
    u = re.sub(r"^www\.", "", u)
    return u.replace("/", "_")


def norm(s: str) -> str:
    s = html.unescape(s)
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = s.replace("\u2013", "-").replace("\u2014", "-").replace("\u00a0", " ").replace("\u2026", "...")
    s = re.sub(r"[\u2022\u25aa\u2023]", " ", s)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return re.sub(r" ([.,;:])", r"\1", s)


@lru_cache(maxsize=None)
def text_of(url: str):
    """The source's text, or None when it is not in the cache (or a PDF cannot be read here)."""
    if not CACHE:
        return None
    root = Path(CACHE)
    for name in (slug(url), slug(url).rstrip("_"), slug(url) + "_"):
        p = root / name
        if p.is_file():
            break
    else:
        return None
    raw = p.read_bytes()
    if raw[:5] == b"%PDF-":
        if not shutil.which("pdftotext"):
            return None
        out = subprocess.run(["pdftotext", "-q", str(p), "-"], capture_output=True)
        return norm(out.stdout.decode("utf-8", "replace"))
    t = raw.decode("utf-8", "replace")
    t = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    return norm(t)


def found(quote: str, text: str) -> bool:
    pos = 0
    for piece in [norm(x) for x in re.split(r"\.\.\.|\u2026", quote) if norm(x)]:
        i = text.find(piece, pos)
        if i < 0:
            return False
        pos = i + len(piece)
    return True


def quotes():
    """(preset, url, quote) for every quote tied to a URL."""
    out = []

    # a quote belongs to a URL only when its segment starts with that URL ("URL 'quote'"); a quote from a
    # document that is only linked from the URL ("the PDF linked from URL") is not checked against the page
    def from_source(name, s):
        for seg in re.split(r";\s+(?=https?://)", s.strip()):
            m = URL.match(seg)
            if m:
                for q in SQ.findall(seg[m.end():]):
                    out.append((name, m.group(0), q))

    def walk(name, o):
        if isinstance(o, dict):
            if isinstance(o.get("source"), str):
                from_source(name, o["source"])
                m = URL.fullmatch(o["source"].strip())
                if m and isinstance(o.get("says"), str):
                    out.extend((name, m.group(0), q) for q in DQ.findall(o["says"]))
            for v in o.values():
                walk(name, v)
        elif isinstance(o, list):
            for v in o:
                walk(name, v)

    for f in sorted(LIB.glob("*.json")):
        walk(f.stem, json.loads(f.read_text()))
    return out


ALL = quotes()


def audit():
    checked, wrong, missing = [], [], []
    for name, url, q in ALL:
        t = text_of(url)
        if t is None:
            missing.append((name, url, q))
        elif found(q, t):
            checked.append((name, url, q))
        else:
            wrong.append((name, url, q))
    return checked, wrong, missing


def test_the_quote_finder_is_strict():
    t = norm("The BitZero V2 is the update to our original BitZero touch probe.")
    assert found("BitZero V2 is the update", t)
    assert found("The BitZero V2 ... touch probe", t)
    assert not found("BitZero is an optional accessory", t)
    assert not found("touch probe ... The BitZero V2", t)  # pieces out of order


@pytest.mark.skipif(not CACHE, reason="OTTERCNC_SOURCE_CACHE is not set")
@pytest.mark.parametrize("name,url,quote", ALL, ids=[f"{n}:{slug(u)[:40]}:{i}" for i, (n, u, q) in enumerate(ALL)])
def test_quote_is_in_its_source(name, url, quote):
    t = text_of(url)
    if t is None:
        pytest.skip(f"{slug(url)} not in the source cache")
    assert found(quote, t), f"{name}: {quote!r} is not in {url}"


if __name__ == "__main__":
    c, w, m = audit()
    print(f"quotes {len(ALL)}: checked {len(c)}, wrong {len(w)}, uncheckable {len(m)}")
    for n, u, q in w:
        print(f"WRONG {n}: {u} '{q}'")
    for n, u, q in m:
        print(f"UNCHECKABLE {n}: {u} '{q}'")
