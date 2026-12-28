"""Updates, part 1: the release feed, the file for this computer, download and SHA-256 check.

The feed is ottercnc.org/latest.json (website/functions/latest.json.js), built from the newest
GitHub release:

  {"version": "0.2.0", "build": 412, "date": "2026-12-21", "notes": "...",
   "page": "https://www.ottercnc.org/download.html",
   "sha256sums": "https://github.com/.../releases/download/v0.2.0+412/SHA256SUMS",
   "files": {"OtterCNC-mac-apple-silicon.dmg": {"name": ..., "url": ..., "size": 123}, ...,
             "SHA256SUMS": {...}}}

On start (settings.json "update_check", default on) and from the menu, one GET of the feed. A
newer build puts a chip in the page; clicking it downloads this computer's file into
<data root>/updates/, checks its SHA-256 against SHA256SUMS of the same release (refused on any
mismatch or a missing line), and hands the file to install.py. OTTERCNC_UPDATE_FEED points the
app at another feed (tests use a local one). A check that fails (offline, bad JSON, a slow
server) is logged and ignored: it never blocks or changes the app.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform as _platform
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, NamedTuple

FEED_URL = "https://www.ottercnc.org/latest.json"
DOWNLOAD_PAGE = "https://ottercnc.org/download.html"
FEED_ENV = "OTTERCNC_UPDATE_FEED"
TIMEOUT_S = 5.0
RETRY_S = 1.0        # between the two tries of one check
DOWNLOAD_TIMEOUT_S = 30.0  # per read, not for the whole file
MAX_FEED_BYTES = 64 * 1024
MAX_SUMS_BYTES = 64 * 1024
MAX_FILE_BYTES = 2 * 1024 ** 3
CHUNK = 256 * 1024
SUMS_NAME = "SHA256SUMS"
UPDATES_DIR = "updates"
_VERSION = re.compile(r"^\d+(\.\d+){0,3}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9._+-]{1,120}$")
_PAGE_PREFIXES = ("https://ottercnc.org/", "https://www.ottercnc.org/", "https://downloads.ottercnc.org/")
# Where release files may come from: GitHub releases (and the CDN its links redirect to) and our
# own site. A feed named by OTTERCNC_UPDATE_FEED may also serve files from its own origin.
TRUSTED_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com",
                 "ottercnc.org", "www.ottercnc.org", "downloads.ottercnc.org")

# The release file each build updates from (.github/workflows/desktop.yml, release job).
ASSETS = {
    ("darwin", "arm64"): "OtterCNC-mac-apple-silicon.dmg",
    ("darwin", "x86_64"): "OtterCNC-mac-intel.dmg",
    ("win32", "amd64"): "OtterCNC-windows-x64-Setup.exe",
    ("win32", "x86_64"): "OtterCNC-windows-x64-Setup.exe",
    ("linux", "x86_64"): "OtterCNC-linux-x86_64.AppImage",
    ("linux", "amd64"): "OtterCNC-linux-x86_64.AppImage",
}


class UpdateError(Exception):
    """A download or check that must not be installed; str() is the one line the chip shows."""


class Asset(NamedTuple):
    name: str
    url: str
    size: int


class Update(NamedTuple):
    version: str
    page: str
    notes: str
    build: int = 0
    asset: Asset | None = None  # None: no file for this computer in the feed (the chip links the page)
    sums_url: str = ""


def feed_url(env: dict | None = None) -> str:
    env = os.environ if env is None else env
    return env.get(FEED_ENV) or FEED_URL


def asset_name(platform: str = sys.platform, machine: str | None = None) -> str | None:
    """The release file for this OS and CPU; None where no build exists."""
    machine = (machine or _platform.machine()).lower()
    plat = "linux" if platform.startswith("linux") else platform
    return ASSETS.get((plat, machine))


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


def trusted_url(url, feed: str | None = None) -> bool:
    """https from GitHub releases or our site; or the same origin as a feed set by the environment."""
    if not isinstance(url, str):
        return False
    u = urllib.parse.urlsplit(url)
    if u.scheme == "https" and (u.hostname or "") in TRUSTED_HOSTS:
        return True
    if feed and feed != FEED_URL:
        f = urllib.parse.urlsplit(feed)
        return (u.scheme, u.hostname, u.port) == (f.scheme, f.hostname, f.port) and u.scheme in ("http", "https")
    return False


def same_release(a: str, b: str) -> bool:
    """Both files come from one release: the same folder (…/releases/download/<tag>/)."""
    return a.rsplit("/", 1)[0] == b.rsplit("/", 1)[0]


def pick_asset(feed: dict, name: str | None, url: str | None = None) -> tuple[Asset | None, str]:
    """This computer's file and the SHA256SUMS URL from the feed; (None, "") when either is
    missing or not from a trusted place."""
    files = feed.get("files") if isinstance(feed.get("files"), dict) else {}
    f = files.get(name) if name else None
    sums = feed.get("sha256sums")
    if not isinstance(sums, str):
        s = files.get(SUMS_NAME)
        sums = s.get("url") if isinstance(s, dict) else None
    if not isinstance(f, dict) or not trusted_url(f.get("url"), url) or not trusted_url(sums, url):
        return None, ""
    if not same_release(f["url"], sums) or not _SAFE_NAME.match(str(name)):
        return None, ""
    size = f.get("size")
    size = int(size) if isinstance(size, (int, float)) and not isinstance(size, bool) and 0 < size <= MAX_FILE_BYTES else 0
    return Asset(str(name), f["url"], size), sums


def newer(feed: dict, current: dict, url: str | None = None, asset: str | None = None) -> Update | None:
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
    try:
        build = int(feed.get("build", 0))
    except (TypeError, ValueError):
        build = 0
    a, sums = pick_asset(feed, asset_name() if asset is None else asset, url)
    return Update(feed["version"], page, notes[:200], build, a, sums)


def _get(url: str, limit: int, current: dict, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"OtterCNC/{current.get('version')}",
                                               "Accept": "application/json, text/plain, */*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - feed/release URLs only
        raw = r.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("answer too large")
    return raw


def fetch(current: dict, url: str | None = None, timeout: float = TIMEOUT_S) -> tuple[Update | None, str | None]:
    """One GET of the feed: (Update or None, None) or (None, why it failed)."""
    url = url or feed_url()
    try:
        for left in (1, 0):
            try:
                raw = _get(url, MAX_FEED_BYTES, current, timeout)
                break
            except OSError:   # one dropped or garbled connection (Wi-Fi roaming, a proxy) is tried once more
                if not left:
                    raise
                time.sleep(RETRY_S)
        found = newer(parse_feed(raw), current, url)
    except Exception as exc:  # offline, DNS, TLS, bad JSON: never the app's problem
        why = f"{type(exc).__name__}: {exc}"
        print(f"desktop: update check skipped ({why})", file=sys.stderr, flush=True)
        return None, why
    print(f"desktop: update check: {'newer ' + found.version if found else 'up to date'}", flush=True)
    return found, None


def check(current: dict, url: str | None = None, timeout: float = TIMEOUT_S) -> Update | None:
    """One GET of the feed; None when up to date or when anything goes wrong (logged)."""
    return fetch(current, url, timeout)[0]


# ------------------------------------------------------------------ SHA256SUMS
def parse_sums(text: str) -> dict[str, str]:
    """`sha256sum` output (`<hex>  <name>` or `<hex> *<name>`) as {name: hex}."""
    out = {}
    for line in text.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        h, name = parts[0].lower(), parts[1].lstrip("*").strip()
        if _HEX64.match(h) and name:
            out[name] = h
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def expected_sha256(u: Update, current: dict, timeout: float = TIMEOUT_S) -> str:
    try:
        text = _get(u.sums_url, MAX_SUMS_BYTES, current, timeout).decode("utf-8", "replace")
    except Exception as exc:
        raise UpdateError(f"could not read {SUMS_NAME} ({type(exc).__name__})") from exc
    want = parse_sums(text).get(u.asset.name)
    if not want:
        raise UpdateError(f"{SUMS_NAME} has no line for {u.asset.name}")
    return want


# ------------------------------------------------------------------ download
Progress = Callable[[int, int], None]  # (bytes so far, total or 0)


def download(url: str, dest: Path, size: int, current: dict, progress: Progress | None = None,
             cancelled: Callable[[], bool] = lambda: False) -> str:
    """Stream url to dest (via dest.part); returns its SHA-256. The file appears only when complete."""
    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    got = 0
    req = urllib.request.Request(url, headers={"User-Agent": f"OtterCNC/{current.get('version')}"})
    try:
        with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT_S) as r, open(part, "wb") as f:  # noqa: S310
            total = int(r.headers.get("Content-Length") or 0) or size
            if size and total and total != size:
                raise UpdateError(f"the server sent {total} bytes, the feed says {size}")
            limit = min(MAX_FILE_BYTES, int(size * 1.01) + 1) if size else MAX_FILE_BYTES
            last = 0.0
            while True:
                if cancelled():
                    raise UpdateError("cancelled")
                block = r.read(CHUNK)
                if not block:
                    break
                got += len(block)
                if got > limit:
                    raise UpdateError("the download is larger than the release says")
                h.update(block)
                f.write(block)
                if progress is not None and time.monotonic() - last > 0.2:
                    last = time.monotonic()
                    progress(got, total)
        if size and got != size:
            raise UpdateError(f"the download stopped at {got} of {size} bytes")
        os.replace(part, dest)
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    except Exception as exc:
        part.unlink(missing_ok=True)
        raise UpdateError(f"download failed ({type(exc).__name__}: {exc})") from exc
    if progress is not None:
        progress(got, got)
    return h.hexdigest()


def updates_dir(root: Path) -> Path:
    return Path(root) / UPDATES_DIR


def clear_downloads(root: Path) -> None:
    """Remove earlier downloads (at launch: they were installed, or will be fetched again)."""
    shutil.rmtree(updates_dir(root), ignore_errors=True)


def fetch_verified(u: Update, root: Path, current: dict, progress: Progress | None = None,
                   cancelled: Callable[[], bool] = lambda: False) -> Path:
    """Download this computer's file for u into <root>/updates/<version>+<build>/ and check it
    against SHA256SUMS of the same release. Returns the verified file; UpdateError otherwise
    (and nothing is left behind that could be installed)."""
    if u.asset is None or not u.sums_url:
        raise UpdateError("the release has no file for this computer")
    want = expected_sha256(u, current)
    clear_downloads(root)  # one download at a time is enough
    folder = updates_dir(root) / f"{u.version}+{u.build}"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / u.asset.name
    got = download(u.asset.url, dest, u.asset.size, current, progress, cancelled)
    if got != want:
        dest.unlink(missing_ok=True)
        print(f"desktop: update refused: {u.asset.name} SHA-256 {got} != {SUMS_NAME} {want}", flush=True)
        raise UpdateError("checksum mismatch: the download was deleted")
    print(f"desktop: update {u.version}+{u.build} downloaded and verified ({dest}, sha256 {got})", flush=True)
    return dest
