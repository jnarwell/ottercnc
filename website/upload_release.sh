#!/bin/bash
# Upload a built OtterCNC release to the Cloudflare R2 bucket behind downloads.ottercnc.org.
# Prepared, not yet run: the bucket and its custom domain must exist first (see the end).
#
#   website/upload_release.sh VERSION [ARTIFACTS_DIR]
#   DRY_RUN=1 website/upload_release.sh 0.1.0 ~/Downloads/run-123     prints what it would do
#
# ARTIFACTS_DIR is either the folder `gh run download <run-id>` writes for the desktop workflow
# (one subfolder per build: OtterCNC-macos-arm64/OtterCNC.dmg, OtterCNC-windows-x64/..., ...)
# or desktop/dist after a local build (default; then only this Mac's build is found).
#
# Bucket layout (ottercnc-downloads):
#   v<VERSION>/OtterCNC-<VERSION>-<key>.<ext>   immutable, cached for a year
#   latest/OtterCNC-<key>.<ext>                 the same bytes under a fixed name (download.html links)
#   latest.json                                 the feed the app's update check and download.html read
# Keys: macos-arm64 (.dmg), macos-x86_64 (.dmg), windows-x64 (-Setup.exe), windows-x64-zip (.zip),
# linux-x86_64 (.AppImage).
#
# Needs: Node 18 (npx wrangler@3), `npx wrangler@3 login` once (or CLOUDFLARE_API_TOKEN with R2 edit
# and CLOUDFLARE_ACCOUNT_ID), shasum. Wrangler uploads one object up to 300 MiB; bigger files are
# refused here with a pointer to the S3 API.
set -euo pipefail

BUCKET=${BUCKET:-ottercnc-downloads}
BASE_URL=${BASE_URL:-https://downloads.ottercnc.org}
PAGE_URL=${PAGE_URL:-https://ottercnc.org/download.html}
WRANGLER=${WRANGLER:-npx --yes wrangler@3}
MAX_BYTES=$((300 * 1024 * 1024))
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/.." && pwd)

VERSION=${1:-}
DIR=${2:-$REPO/desktop/dist}
if ! [[ "$VERSION" =~ ^[0-9]+(\.[0-9]+){0,3}$ ]]; then
  echo "usage: $0 VERSION [ARTIFACTS_DIR]   (VERSION as dotted integers, e.g. 0.1.0)" >&2
  exit 2
fi
[ -d "$DIR" ] || { echo "no artifacts folder: $DIR" >&2; exit 2; }
NOTES=${NOTES:-}
BUILD=${BUILD:-$(git -C "$REPO" rev-list --count HEAD 2>/dev/null || echo 0)}

run() {
  if [ -n "${DRY_RUN:-}" ]; then printf '[dry run]'; printf ' %q' "$@"; echo; else "$@"; fi
}

# first existing file among the candidates
pick() {
  for f in "$@"; do
    if [ -n "$f" ] && [ -f "$f" ]; then echo "$f"; return 0; fi
  done
  return 0
}

local_mac_key() {
  case "$(uname -m)" in arm64) echo macos-arm64 ;; *) echo macos-x86_64 ;; esac
}

file_for() {  # key -> local file ("" when this release has none)
  case $1 in
    macos-arm64) pick "$DIR/OtterCNC-macos-arm64/OtterCNC.dmg" \
                      "$( [ "$(uname -s)" = Darwin ] && [ "$(local_mac_key)" = macos-arm64 ] && echo "$DIR/OtterCNC.dmg")" ;;
    macos-x86_64) pick "$DIR/OtterCNC-macos-x86_64/OtterCNC.dmg" \
                       "$( [ "$(uname -s)" = Darwin ] && [ "$(local_mac_key)" = macos-x86_64 ] && echo "$DIR/OtterCNC.dmg")" ;;
    windows-x64) pick "$DIR/OtterCNC-windows-x64/OtterCNC-Setup.exe" "$DIR/OtterCNC-Setup.exe" ;;
    windows-x64-zip) pick "$DIR/OtterCNC-windows-x64/OtterCNC-windows-x64.zip" "$DIR/OtterCNC-windows-x64.zip" ;;
    linux-x86_64) pick "$DIR/OtterCNC-linux-x86_64/OtterCNC-x86_64.AppImage" "$DIR/OtterCNC-x86_64.AppImage" ;;
  esac
}

remote_name() {  # key -> file name in the bucket (without folder)
  case $1 in
    macos-*) echo "OtterCNC-$2$1.dmg" ;;
    windows-x64) echo "OtterCNC-$2windows-x64-Setup.exe" ;;
    windows-x64-zip) echo "OtterCNC-$2windows-x64.zip" ;;
    linux-*) echo "OtterCNC-$2$1.AppImage" ;;
  esac
}

content_type() {
  case $1 in
    *.dmg) echo application/x-apple-diskimage ;;
    *.exe) echo application/vnd.microsoft.portable-executable ;;
    *.zip) echo application/zip ;;
    *.AppImage) echo application/vnd.appimage ;;
    *.json) echo application/json ;;
    *) echo application/octet-stream ;;
  esac
}

put() {  # local-file bucket-key cache-control
  run $WRANGLER r2 object put "$BUCKET/$2" --file "$1" --content-type "$(content_type "$2")" \
    --cache-control "$3"
}

KEYS="macos-arm64 macos-x86_64 windows-x64 windows-x64-zip linux-x86_64"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
ENTRIES="$WORK/entries.jsonl"
: > "$ENTRIES"
FOUND=0

for key in $KEYS; do
  f=$(file_for "$key")
  if [ -z "$f" ]; then
    echo "-- $key: not in $DIR (skipped)"
    continue
  fi
  size=$(wc -c < "$f" | tr -d ' ')
  if [ "$size" -gt "$MAX_BYTES" ]; then
    echo "!! $key: $f is $((size / 1048576)) MiB; wrangler uploads up to 300 MiB." >&2
    echo "   Upload it with the S3 API instead (rclone or aws s3 cp against" >&2
    echo "   https://<account-id>.r2.cloudflarestorage.com), then rerun for the rest." >&2
    exit 1
  fi
  sha=$(shasum -a 256 "$f" | cut -d' ' -f1)
  versioned=$(remote_name "$key" "$VERSION-")
  fixed=$(remote_name "$key" "")
  echo "== $key: $f ($((size / 1048576)) MiB, sha256 $sha)"
  put "$f" "v$VERSION/$versioned" "public, max-age=31536000, immutable"
  put "$f" "latest/$fixed" "public, max-age=300"
  printf '{"key":"%s","name":"%s","url":"%s/v%s/%s","latest_url":"%s/latest/%s","size":%s,"sha256":"%s"}\n' \
    "$key" "$versioned" "$BASE_URL" "$VERSION" "$versioned" "$BASE_URL" "$fixed" "$size" "$sha" >> "$ENTRIES"
  FOUND=$((FOUND + 1))
done

[ "$FOUND" -gt 0 ] || { echo "no OtterCNC builds found in $DIR" >&2; exit 1; }

# latest.json: written by Python (always present where these builds are made) so notes are escaped
python3 - "$ENTRIES" "$WORK/latest.json" "$VERSION" "$BUILD" "$PAGE_URL" "$NOTES" <<'PY'
import json, sys, time
entries, out, version, build, page, notes = sys.argv[1:7]
files = {}
for line in open(entries):
    e = json.loads(line)
    files[e.pop("key")] = e
feed = {"version": version, "build": int(build or 0), "date": time.strftime("%Y-%m-%d"),
        "notes": notes, "page": page, "files": files}
json.dump(feed, open(out, "w"), indent=1)
PY
echo "== latest.json"
cat "$WORK/latest.json"; echo
put "$WORK/latest.json" "v$VERSION/latest.json" "public, max-age=31536000, immutable"
put "$WORK/latest.json" "latest.json" "public, max-age=60, must-revalidate"
echo "== done: $FOUND build(s) for $VERSION${DRY_RUN:+ (dry run: nothing uploaded)}"

# Before the first real run:
#   npx wrangler@3 r2 bucket create ottercnc-downloads
#   Cloudflare dashboard > R2 > ottercnc-downloads > Settings > Custom Domains: downloads.ottercnc.org
#     (ottercnc.org must be a zone on the same account; this adds the DNS record)
#   CORS on the bucket so download.html can read latest.json: allow GET from https://ottercnc.org
#   (the page still works without it, using the fixed latest/ links)
