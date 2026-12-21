"""Update check: on start, one GET of the release feed; if it names a newer build, the page shows
one quiet "Update available" chip that links to the download page. Nothing is downloaded or
installed by the app.

The feed is the latest.json that website/upload_release.sh writes next to the builds:

  {"version": "0.2.0", "build": 412, "date": "2026-12-21", "notes": "...",
   "page": "https://ottercnc.org/download.html",
   "files": {"macos-arm64": {"name": "OtterCNC.dmg", "url": "...", "size": 123, "sha256": "..."}, ...}}

Off with settings.json "update_check": false. OTTERCNC_UPDATE_FEED points it at another feed
(tests use a local one). Any failure (offline, bad JSON, a slow server) is logged and ignored:
the check never blocks or changes the app.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from typing import NamedTuple

FEED_URL = "https://www.ottercnc.org/latest.json"
DOWNLOAD_PAGE = "https://ottercnc.org/download.html"
FEED_ENV = "OTTERCNC_UPDATE_FEED"
TIMEOUT_S = 5.0
MAX_FEED_BYTES = 64 * 1024
_VERSION = re.compile(r"^\d+(\.\d+){0,3}$")
_PAGE_PREFIXES = ("https://ottercnc.org/", "https://www.ottercnc.org/", "https://downloads.ottercnc.org/")


class Update(NamedTuple):
    version: str
    page: str
    notes: str


def feed_url(env: dict | None = None) -> str:
    env = os.environ if env is None else env
    return env.get(FEED_ENV) or FEED_URL


def version_key(version: str, build=0) -> tuple:
    """(1, 2, 0, 0, build) for "1.2" and build; versions are dotted integers."""
    parts = [int(p) for p in version.split(".")]
    try:
        b = int(build)
    except (TypeError, ValueError):
        b = 0
    return tuple(parts + [0] * (4 - len(parts))) + (b,)


def parse_feed(raw: bytes) -> dict:
    """The feed as a dict, or ValueError naming what is wrong with it."""
    feed = json.loads(raw.decode("utf-8"))
    if not isinstance(feed, dict):
        raise ValueError("feed is not a JSON object")
    v = feed.get("version")
    if not isinstance(v, str) or not _VERSION.match(v):
        raise ValueError(f"feed version {v!r} is not dotted integers")
    return feed


def newer(feed: dict, current: dict) -> Update | None:
    """An Update when the feed's build is newer than the running one, else None."""
    cur_v = str(current.get("version") or "0")
    if not _VERSION.match(cur_v):  # a source run ("0.1.0-dev") never nags
        return None
    if version_key(feed["version"], feed.get("build", 0)) <= version_key(cur_v, current.get("build", 0)):
        return None
    page = feed.get("page")
    if not (isinstance(page, str) and page.startswith(_PAGE_PREFIXES)):
        page = DOWNLOAD_PAGE  # the feed never sends the app to another site
    notes = feed.get("notes") if isinstance(feed.get("notes"), str) else ""
    return Update(feed["version"], page, notes[:200])


def check(current: dict, url: str | None = None, timeout: float = TIMEOUT_S) -> Update | None:
    """One GET of the feed; None when up to date or when anything goes wrong (logged)."""
    url = url or feed_url()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"OtterCNC/{current.get('version')}",
                                                   "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - our own feed URL
            raw = r.read(MAX_FEED_BYTES + 1)
        if len(raw) > MAX_FEED_BYTES:
            raise ValueError("feed too large")
        found = newer(parse_feed(raw), current)
    except Exception as exc:  # offline, DNS, TLS, bad JSON: never the app's problem
        print(f"desktop: update check skipped ({type(exc).__name__}: {exc})", file=sys.stderr, flush=True)
        return None
    print(f"desktop: update check: {'newer ' + found.version if found else 'up to date'}", flush=True)
    return found
