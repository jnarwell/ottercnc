#!/bin/sh
# studio-bridge installer, for the LinuxCNC computer. No root needed, nothing outside $HOME.
#
#   from Studio's "Share installer" link:   curl -fsSL http://<studio-ip>:8848/install.sh | sh
#   from a copied bundle:                   tar xzf studio-bridge-*.tar.gz && sh studio-bridge/install.sh
#   options (after `sh -s --` when piped):  --service   start at login (systemd user service)
#                                           --no-mdns   skip the optional zeroconf download
#
# What it does: checks Python 3.9+ and that Python can import LinuxCNC's module; copies the
# bridge to ~/.local/share/studio-bridge; makes a venv that can still see LinuxCNC's module
# (--system-site-packages) when python3-venv is installed, else uses the system Python directly;
# puts `studio-bridge` in ~/.local/bin; runs `studio-bridge doctor`. Re-running it upgrades.
set -eu

SERVICE=0
MDNS=1
for a in "$@"; do
  case "$a" in
    --service) SERVICE=1 ;;
    --no-mdns) MDNS=0 ;;
    *) echo "unknown option $a" >&2; exit 2 ;;
  esac
done

say() { printf '%s\n' "studio-bridge: $*"; }
die() { printf '%s\n' "studio-bridge: $*" >&2; exit 1; }

PY=$(command -v python3 || true)
[ -n "$PY" ] || die "python3 not found. LinuxCNC 2.9 ships it; on 2.8 (Debian 10, Python 2.7) upgrade LinuxCNC first."
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
  || die "$("$PY" --version 2>&1) is too old: the bridge needs Python 3.9+ (LinuxCNC 2.9 on Debian 11/12 has it)."
if "$PY" -c 'import linuxcnc' 2>/dev/null; then
  say "LinuxCNC's Python module found ($("$PY" --version 2>&1))"
else
  say "WARNING: $PY cannot import 'linuxcnc'. Is LinuxCNC installed on this computer? The bridge will"
  say "         install anyway; doctor will say what is missing."
fi

BASE="${STUDIO_BRIDGE_URL:-}"
SRC=""
HERE=$(cd "$(dirname "$0" 2>/dev/null || echo .)" 2>/dev/null && pwd || echo .)
if [ -d "$HERE/studio_bridge" ]; then
  SRC="$HERE"
else
  # piped from curl: the bundle sits next to install.sh on the same server
  [ -n "$BASE" ] || die "run this from an unpacked bundle, or set STUDIO_BRIDGE_URL to where the bundle is served"
  TMP=$(mktemp -d)
  trap 'rm -rf "$TMP"' EXIT
  if command -v curl >/dev/null; then curl -fsSL "$BASE/studio-bridge.tar.gz" -o "$TMP/b.tgz"
  else wget -q "$BASE/studio-bridge.tar.gz" -O "$TMP/b.tgz"; fi
  tar xzf "$TMP/b.tgz" -C "$TMP"
  SRC="$TMP/studio-bridge"
fi
[ -f "$SRC/studio_bridge/__init__.py" ] || die "bundle is incomplete ($SRC)"

DEST="$HOME/.local/share/studio-bridge"
mkdir -p "$DEST" "$HOME/.local/bin"
rm -rf "$DEST/app.new"
mkdir -p "$DEST/app.new"
cp -R "$SRC/studio_bridge" "$DEST/app.new/"
rm -rf "$DEST/app"
mv "$DEST/app.new" "$DEST/app"
VERSION=$("$PY" -c "import sys; sys.path.insert(0, '$DEST/app'); import studio_bridge; print(studio_bridge.VERSION)")

RUNPY="$PY"
if [ ! -x "$DEST/venv/bin/python" ]; then
  "$PY" -m venv --system-site-packages "$DEST/venv" 2>/dev/null || rm -rf "$DEST/venv"
fi
if [ -x "$DEST/venv/bin/python" ]; then
  RUNPY="$DEST/venv/bin/python"
  if [ "$MDNS" = 1 ]; then
    "$DEST/venv/bin/python" -m pip install -q zeroconf 2>/dev/null \
      && say "zeroconf installed: Studio will find this machine by itself" \
      || say "zeroconf not installed (no network?): Studio still finds the bridge by broadcast or IP"
  fi
else
  say "python3-venv is not installed: using the system Python (mDNS off; sudo apt install python3-venv to add it)"
fi

cat > "$HOME/.local/bin/studio-bridge" <<EOF
#!/bin/sh
PYTHONPATH="$DEST/app\${PYTHONPATH:+:\$PYTHONPATH}" exec "$RUNPY" -m studio_bridge "\$@"
EOF
chmod 755 "$HOME/.local/bin/studio-bridge"
say "installed studio-bridge $VERSION in $DEST"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) say "add ~/.local/bin to PATH (or log out and in again)";; esac

if [ "$SERVICE" = 1 ]; then
  "$HOME/.local/bin/studio-bridge" install-service --enable || say "could not set up the service; run: studio-bridge serve"
fi

"$HOME/.local/bin/studio-bridge" doctor || true
cat <<EOF

Next:
  studio-bridge serve        # prints a 6-digit pairing code
  then in Studio: Machines > Add a machine, pick this computer, type the code.
Studio starts watch-only: it reads, never commands. Raise it later, here:  studio-bridge allow override
EOF
