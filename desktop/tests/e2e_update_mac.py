"""End to end on this Mac, with a real build: download -> verify -> replace -> relaunch.

  uv run python tests/e2e_update_mac.py [--app dist/OtterCNC.app] [--work DIR]

1. copies the built OtterCNC.app to <work>/Applications (never the real /Applications)
2. makes a "newer" build from it: the same app with build + 1000 in its version.json,
   re-signed ad hoc, packed into OtterCNC-mac-apple-silicon.dmg (or -intel) with hdiutil
3. serves a fake feed + release + SHA256SUMS on 127.0.0.1 (random port)
4. starts the copy in the Simulator with its own data root (no cameras, mics or serial) and
   OTTERCNC_UPDATE_FEED pointing at the fake feed
5. waits for someone to click "Update to …" in the chip (the script does not click), then
   checks: the DMG was downloaded, the old process exited, the bundle on disk is the new build,
   a new process from that bundle is running with the same data root and reports itself up to
   date against the feed (so it is the new build), and the data root's files are untouched
6. quits the new copy (SIGTERM to its pid only) and prints PASS or FAIL
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fake_release import FakeRelease  # noqa: E402

DESK = HERE.parent


def sh(*cmd, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), check=True, capture_output=True, text=True, **kw)


def pids_for(marker: str) -> list[int]:
    """OtterCNC app processes started with this data root (not the update helper or `open`)."""
    r = subprocess.run(["pgrep", "-f", marker], capture_output=True, text=True)
    return [int(p) for p in r.stdout.split()
            if int(p) != os.getpid() and "OtterCNC.app/Contents/MacOS/OtterCNC" in exe_of(int(p))]


def exe_of(pid: int) -> str:
    return subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def version_json(app: Path) -> Path:
    hits = [p for p in app.rglob("version.json") if p.is_file() and not p.is_symlink()]
    if len(hits) != 1:
        raise SystemExit(f"expected one version.json in {app}, found {hits}")
    return hits[0]


def snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and p.parts[len(root.parts)] in ("machines", "jobs", "keep")}


def wait(cond, s: float, what: str):
    end = time.time() + s
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.5)
    raise SystemExit(f"FAIL: timed out waiting for {what}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", default=str(DESK / "dist" / "OtterCNC.app"))
    ap.add_argument("--work", default=str(DESK / "build" / "e2e-update"))
    ap.add_argument("--click-timeout", type=float, default=600)
    a = ap.parse_args()
    built, work = Path(a.app).resolve(), Path(a.work).resolve()
    shutil.rmtree(work, ignore_errors=True)
    apps, data, newer = work / "Applications", work / "data", work / "newer"
    for d in (apps, data, newer):
        d.mkdir(parents=True)

    # 1-2: the running copy and a newer build
    app = apps / "OtterCNC.app"
    sh("ditto", str(built), str(app))
    old_v = json.loads(version_json(app).read_text())
    new_build = int(old_v["build"]) + 1000
    nb = newer / "OtterCNC.app"
    sh("ditto", str(built), str(nb))
    vj = version_json(nb)
    vj.write_text(json.dumps({**old_v, "build": str(new_build), "commit": old_v["commit"] + "-e2e"}))
    sh("codesign", "--force", "--deep", "--sign", "-", str(nb))
    sh("codesign", "--verify", "--deep", "--strict", str(nb))
    os.symlink("/Applications", newer / "Applications")
    arch = "apple-silicon" if platform.machine() == "arm64" else "intel"
    dmg = work / f"OtterCNC-mac-{arch}.dmg"
    sh("hdiutil", "create", "-quiet", "-volname", "OtterCNC", "-srcfolder", str(newer), "-fs", "HFS+",
       "-format", "UDZO", "-ov", str(dmg))
    print(f"running build {old_v['version']}+{old_v['build']}, newer build {old_v['version']}+{new_build} "
          f"({dmg.stat().st_size // 1_000_000} MB DMG)", flush=True)

    # 3: the fake feed and release
    rel = FakeRelease(old_v["version"], new_build)
    rel.add(dmg.name, dmg)
    print(f"feed {rel.feed_url}", flush=True)

    # 4: data root the update must keep
    (data / "machines").mkdir()
    (data / "jobs").mkdir()
    (data / "keep").mkdir()
    (data / "machines" / "mine.json").write_text('{"name": "e2e machine", "kept": true}')
    (data / "jobs" / "e2e.nc").write_text("G0 X0 Y0\n")
    (data / "keep" / "big.bin").write_bytes(os.urandom(1 << 20))
    (data / "settings.json").write_text(json.dumps({"machine": "simulator", "first_run_done": True,
                                                    "update_check": True, "portd": False}))
    before = snapshot(data)
    marker = str(data)
    if pids_for(marker):
        raise SystemExit("an OtterCNC with this data root is already running")
    sh("open", "-n", "--env", f"OTTERCNC_UPDATE_FEED={rel.feed_url}", str(app), "--args",
       "--data-root", str(data), "--machine", "simulator")
    old_pid = wait(lambda: pids_for(marker), 60, "the app to start")[0]
    print(f"started pid {old_pid}: {exe_of(old_pid)}", flush=True)
    log = lambda: "".join(p.read_text(errors="replace") for p in sorted((data / "logs").glob("ottercnc-*.log")))  # noqa: E731
    wait(lambda: "update check: newer" in log(), 90, "the update check to find the newer build")
    print(">>> chip is up: click \"Update to …\" bottom right of the OtterCNC window", flush=True)

    # 5: the person clicks; then everything else happens by itself
    wait(lambda: any(h.endswith(dmg.name) for h in rel.hits), a.click_timeout, "the click (download of the DMG)")
    t_click = time.time()
    print("download started", flush=True)
    wait(lambda: old_pid not in pids_for(marker), 120, "the old app to quit")
    new_pid = wait(lambda: [p for p in pids_for(marker) if p != old_pid], 120, "the new build to start")[0]
    print(f"relaunched pid {new_pid} after {time.time() - t_click:.1f} s: {exe_of(new_pid)}", flush=True)
    on_disk = json.loads(version_json(app).read_text())
    assert int(on_disk["build"]) == new_build, f"bundle on disk is build {on_disk['build']}"
    assert str(app) in exe_of(new_pid), "the new process is not the replaced bundle"
    starts = wait(lambda: log().count("=== OtterCNC start") >= 2 and "update check: up to date" in
                  log().split("=== OtterCNC start")[-1] and log(), 300, "the new build's own update check")
    print(f"new build up and checked the feed {time.time() - t_click:.1f} s after the click", flush=True)
    upd = (data / "logs" / "update.log").read_text()
    assert "replaced" in upd, upd
    assert not (apps / ".OtterCNC-update.app").exists() and not (apps / ".OtterCNC.app.old").exists()
    assert snapshot(data) == before, "the data root changed"
    for line in starts.splitlines():
        if "desktop: update" in line or "OtterCNC start" in line:
            print("  log:", line, flush=True)
    sh("codesign", "--verify", "--deep", "--strict", str(app))

    # 6: quit the new copy (only it)
    os.kill(new_pid, signal.SIGTERM)
    wait(lambda: not pids_for(marker), 30, "the new build to quit")
    rel.close()
    print(f"PASS: build {old_v['build']} -> {new_build} downloaded, verified, replaced in place and "
          f"relaunched; data root unchanged", flush=True)


def close_leftovers() -> None:
    """On any failure: quit every app this script started (its data root only), no windows left up."""
    marker = str(Path(sys.argv[sys.argv.index("--work") + 1] if "--work" in sys.argv else DESK / "build" / "e2e-update"))
    for pid in pids_for(marker):
        os.kill(pid, signal.SIGTERM)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        close_leftovers()
        raise
