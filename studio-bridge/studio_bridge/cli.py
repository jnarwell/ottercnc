"""studio-bridge command line.

  studio-bridge serve [--ini PATH] [--port 7781] [--fake INI] [--tls-cert C --tls-key K]
  studio-bridge doctor [--ini PATH] [--json]
  studio-bridge pair                 a fresh 6-digit pairing code (asks the running bridge)
  studio-bridge allow watch|override|full   the owner's ceiling on this computer
  studio-bridge tokens [--revoke ID] paired Studios
  studio-bridge describe [--ini PATH | --fake INI]   what discovery sees, as JSON
  studio-bridge install-service [--enable]          systemd user service
  studio-bridge check-update | version
"""
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import shutil
import signal
import subprocess
import sys
import threading
import urllib.request
from typing import List, Optional

from . import DEFAULT_PORT, DISCOVERY_PORT, PROTOCOL_MAX, PROTOCOL_MIN, VERSION
from .config import LEVELS, Config, Pairing
from .control import Bridge
from .discover import load_module

log = logging.getLogger("studio-bridge")


def _setup_logging(verbose: bool) -> str:
    root = Config().root
    os.makedirs(root, mode=0o700, exist_ok=True)
    path = os.path.join(root, "bridge.log")
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    fh = logging.handlers.RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    log.handlers[:] = [fh, sh]
    log.setLevel(logging.DEBUG if verbose else logging.INFO)
    return path


def _bridge(args: argparse.Namespace, cfg: dict) -> Bridge:
    fake = getattr(args, "fake", None)
    if fake:
        mod = load_module(fake)
        mod.world.power_on_and_home() if getattr(args, "fake_on", False) else None
        return Bridge(lambda: mod, ini_path=fake, config=cfg)
    return Bridge(load_module, ini_path=getattr(args, "ini", None), config=cfg)


def cmd_serve(args: argparse.Namespace) -> int:
    logpath = _setup_logging(args.verbose)
    conf = Config()
    cfg = conf.load()
    if args.max_level:
        cfg["max_level"] = args.max_level
    port = args.port if args.port is not None else int(cfg.get("port") or DEFAULT_PORT)
    from .server import BridgeServer, _lan_ip, tls_context
    tls, fp = None, None
    cert, key = args.tls_cert or cfg.get("tls_cert"), args.tls_key or cfg.get("tls_key")
    if cert and key:
        tls, fp = tls_context(cert, key)
    pairing = Pairing()
    bridge = _bridge(args, cfg)
    srv = BridgeServer(bridge, cfg, pairing, host=args.host, port=port, tls=tls, cert_fingerprint=fp)
    disc = srv.start_discovery(args.udp_port, mdns=not args.no_mdns) if not args.no_discovery else {}
    bridge.poll()
    code = pairing.new_code() if not pairing.tokens() or args.pair else None
    ip = _lan_ip() if args.host in ("0.0.0.0", "", "::") else args.host
    banner = [
        f"studio-bridge {VERSION} (protocol {PROTOCOL_MIN}-{PROTOCOL_MAX}) listening on {ip}:{srv.port}"
        + (" with TLS" if tls else "")
        + (" (this computer only: --host 0.0.0.0 to let Studio on the network in)" if args.host.startswith("127.") else ""),
        f"LinuxCNC: {'up, ' + str(bridge.version.get('version')) if bridge.up else 'not running yet (' + bridge.down_reason + ')'}",
        f"integration ceiling on this computer: {bridge.ceiling()['level']} (change: studio-bridge allow <level>)",
        f"discovery: UDP {disc.get('udp')}; mDNS: {disc.get('mdns')}" if disc else "discovery: off",
        f"log: {logpath}",
    ]
    if fp:
        banner.append(f"TLS fingerprint (Studio shows the same one): {fp[:16]}...")
    if code:
        banner += ["", f"    PAIRING CODE:  {code[:3]} {code[3:]}    (Studio > Machines > Add a machine; valid 10 min)", ""]
    for line in banner:
        print(line, flush=True)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    srv.start()
    try:
        while not stop.wait(1.0):
            bridge.poll()
    except KeyboardInterrupt:
        pass
    srv.shutdown()
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from .doctor import FAIL, render, run_checks
    cfg = Config().load()
    checks = run_checks(_bridge(args, cfg), cfg, args.port or int(cfg.get("port") or DEFAULT_PORT))
    print(json.dumps(checks, indent=1) if args.json else render(checks))
    return 1 if any(c["status"] == FAIL for c in checks) else 0


def cmd_pair(args: argparse.Namespace) -> int:
    port = args.port or int(Config().load().get("port") or DEFAULT_PORT)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/local/pair-code", timeout=3) as r:  # noqa: S310
            ans = json.loads(r.read())
    except Exception as exc:  # noqa: BLE001
        print(f"the bridge is not answering on port {port} ({exc}). Start it first: studio-bridge serve")
        return 1
    c = ans["code"]
    print(f"PAIRING CODE: {c[:3]} {c[3:]}  (valid {ans['expires_in_s'] // 60} minutes, one use)")
    return 0


def cmd_allow(args: argparse.Namespace) -> int:
    cfg = Config().update(max_level=args.level)
    print(f"integration ceiling is now {cfg['max_level']}. Studio still starts every session at watch and "
          "raises only when a person asks. Restart the bridge (or it applies on the next connection).")
    if args.level != "watch":
        print("Before raising further: techniques.md 5.3 gates (state matched over several jobs, time predictions "
              "within a few percent, override behaviour of your GUI known).")
    return 0


def cmd_tokens(args: argparse.Namespace) -> int:
    p = Pairing()
    if args.revoke:
        print("revoked" if p.revoke(args.revoke) else f"no token {args.revoke}")
        return 0
    for r in p.tokens():
        print(f"{r['id']}  {r['created']}  {r['client']}")
    if not p.tokens():
        print("no Studio is paired yet")
    return 0


def cmd_describe(args: argparse.Namespace) -> int:
    b = _bridge(args, Config().load())
    b.poll()
    print(json.dumps(b.machine or b.describe_offline(), indent=1))
    return 0


UNIT = """[Unit]
Description=Studio bridge for LinuxCNC (docs/linuxcnc/QUICKSTART.md)
After=network-online.target

[Service]
ExecStart={exe} serve
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
"""


def cmd_install_service(args: argparse.Namespace) -> int:
    exe = shutil.which("studio-bridge") or f"{sys.executable} -m studio_bridge"
    d = os.path.expanduser("~/.config/systemd/user")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "studio-bridge.service")
    with open(path, "w") as f:
        f.write(UNIT.format(exe=exe))
    print(f"wrote {path}")
    cmds = [["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "enable", "--now", "studio-bridge"]]
    if args.enable and shutil.which("systemctl"):
        for c in cmds:
            subprocess.run(c, check=False)
        print("enabled. To keep it running while you are logged out: sudo loginctl enable-linger $USER")
    else:
        print("to start it at login:\n  " + "\n  ".join(" ".join(c) for c in cmds))
    return 0


def cmd_check_update(args: argparse.Namespace) -> int:
    from .doctor import check_update
    c = check_update(Config().load().get("update_url"))
    print(c["message"] + (f"\n-> {c['fix']}" if c["fix"] else ""))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="studio-bridge", description="Connect a LinuxCNC machine to Studio.")
    ap.add_argument("--version", action="version", version=f"studio-bridge {VERSION}")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="run the bridge (prints a pairing code)")
    s.add_argument("--ini")
    s.add_argument("--port", type=int)
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--udp-port", type=int, default=DISCOVERY_PORT)
    s.add_argument("--no-discovery", action="store_true")
    s.add_argument("--no-mdns", action="store_true")
    s.add_argument("--pair", action="store_true", help="print a pairing code even if a Studio is paired")
    s.add_argument("--tls-cert")
    s.add_argument("--tls-key")
    s.add_argument("--max-level", choices=LEVELS, help="this run only (default: config.json)")
    s.add_argument("--fake", metavar="INI", help="simulate LinuxCNC from this INI (no LinuxCNC needed)")
    s.add_argument("--fake-on", action="store_true", help="with --fake: start powered on and homed")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(fn=cmd_serve)
    d = sub.add_parser("doctor", help="check everything and say how to fix it")
    d.add_argument("--ini")
    d.add_argument("--fake", metavar="INI")
    d.add_argument("--port", type=int)
    d.add_argument("--json", action="store_true")
    d.set_defaults(fn=cmd_doctor)
    p = sub.add_parser("pair", help="a new pairing code")
    p.add_argument("--port", type=int)
    p.set_defaults(fn=cmd_pair)
    a = sub.add_parser("allow", help="set the integration ceiling on this computer")
    a.add_argument("level", choices=LEVELS)
    a.set_defaults(fn=cmd_allow)
    t = sub.add_parser("tokens", help="list or revoke paired Studios")
    t.add_argument("--revoke")
    t.set_defaults(fn=cmd_tokens)
    de = sub.add_parser("describe", help="print what discovery sees")
    de.add_argument("--ini")
    de.add_argument("--fake", metavar="INI")
    de.set_defaults(fn=cmd_describe)
    i = sub.add_parser("install-service", help="systemd user service")
    i.add_argument("--enable", action="store_true")
    i.set_defaults(fn=cmd_install_service)
    sub.add_parser("check-update").set_defaults(fn=cmd_check_update)
    sub.add_parser("version").set_defaults(fn=lambda a: print(f"studio-bridge {VERSION}") or 0)
    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 2
    return int(args.fn(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
