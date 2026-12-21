#!/bin/bash
# Build OtterCNC for the OS this runs on, into desktop/dist/. PyInstaller does not cross-compile:
# macOS builds on a Mac, Windows on Windows (Git Bash), Linux on Linux. CI runs all three
# (.github/workflows/desktop.yml).
#
#   macOS    dist/OtterCNC.app + dist/OtterCNC.dmg        ad-hoc signed unless SIGN_ID is set:
#            SIGN_ID="Developer ID Application: ..." desktop/build.sh   (then notarize: README.md)
#   Windows  dist/OtterCNC/OtterCNC.exe + dist/OtterCNC-windows-x64.zip
#            + dist/OtterCNC-Setup.exe when Inno Setup (iscc) is installed
#   Linux    dist/OtterCNC/OtterCNC + dist/OtterCNC-<arch>.AppImage (appimagetool: APPIMAGETOOL or
#            downloaded once into build/)
#
# Reproducible inputs: the locked environment (uv.lock), the committed sources (git ls-files),
# SOURCE_DATE_EPOCH = the commit time. Build outputs (build/, dist/) are not committed.
set -euo pipefail
cd "$(dirname "$0")"
DESK=$(pwd)
REPO=$(cd .. && pwd)
SIGN_ID=${SIGN_ID:--}
APP=OtterCNC
case "$(uname -s)" in
  Darwin) OS=mac ;;
  Linux) OS=linux ;;
  MINGW*|MSYS*|CYGWIN*) OS=windows ;;
  *) echo "unsupported OS $(uname -s)"; exit 1 ;;
esac

echo "== environment (uv.lock)"
uv sync --locked --quiet

COMMIT=$(git -C "$REPO" rev-parse --short HEAD)
DIRTY=$(git -C "$REPO" status --porcelain -- tools desktop | grep -q . && echo "+dirty" || true)
export SOURCE_DATE_EPOCH=$(git -C "$REPO" log -1 --format=%ct)
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)
BUILD=$(git -C "$REPO" rev-list --count HEAD)
BUILT=$(uv run python -c "import os,time;print(time.strftime('%Y-%m-%d',time.gmtime(int(os.environ['SOURCE_DATE_EPOCH']))))")
mkdir -p build
printf '{"version": "%s", "build": "%s", "commit": "%s%s", "built": "%s"}\n' \
  "$VERSION" "$BUILD" "$COMMIT" "$DIRTY" "$BUILT" > build/version.json
echo "== $APP $VERSION ($COMMIT$DIRTY, build $BUILD) for $OS"

echo "== icon"
case $OS in
  mac) uv run python make_icon.py build/$APP.icns ;;
  windows) uv run --with pillow python -c "from PIL import Image; Image.open('icons/ottercnc.png').save('build/$APP.ico', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])" ;;
  linux) cp icons/ottercnc.png build/$APP.png ;;
esac

echo "== PyInstaller"
rm -rf "dist/$APP.app" "dist/$APP"
uv run pyinstaller --noconfirm --clean --log-level WARN --distpath dist --workpath build/pyi studio.spec

package_mac() {
  BUNDLE=dist/$APP.app
  echo "== codesign ($([ "$SIGN_ID" = - ] && echo ad-hoc || echo "$SIGN_ID"))"
  if [ "$SIGN_ID" = - ]; then
    codesign --force --deep --sign - "$BUNDLE"
  else
    # inside out: every Mach-O, then the bundle, hardened runtime + entitlements (notarization needs both)
    find "$BUNDLE/Contents" -type f \( -name '*.so' -o -name '*.dylib' -o -perm +111 \) -print0 |
      xargs -0 -I{} codesign --force --timestamp --options runtime --entitlements entitlements.plist --sign "$SIGN_ID" {} 2>/dev/null || true
    codesign --force --timestamp --options runtime --entitlements entitlements.plist --sign "$SIGN_ID" "$BUNDLE"
  fi
  codesign --verify --deep --strict "$BUNDLE"

  echo "== dmg"
  STAGE=build/dmg
  rm -rf "$STAGE" "dist/$APP.dmg"
  mkdir -p "$STAGE"
  ditto "$BUNDLE" "$STAGE/$APP.app"
  uv run --with pillow python make_dmg_bg.py "$STAGE"
  tiffutil -cathidpicheck "$STAGE/dmg-bg.png" "$STAGE/dmg-bg-2x.png" -out "$STAGE/dmg-bg.tiff" 2>/dev/null
  uv run --with dmgbuild dmgbuild -s dmg_settings.py -D app="$STAGE/$APP.app" -D bg="$STAGE/dmg-bg.tiff" "$APP" "dist/$APP.dmg"
  [ "$SIGN_ID" = - ] || codesign --force --timestamp --sign "$SIGN_ID" "dist/$APP.dmg"
  rm -rf "$STAGE"
  du -sh "$BUNDLE" "dist/$APP.dmg"
}

package_windows() {
  echo "== zip"
  rm -f "dist/$APP-windows-x64.zip"
  powershell -NoProfile -Command "Compress-Archive -Path dist/$APP -DestinationPath dist/$APP-windows-x64.zip"
  ISCC=${ISCC:-$(command -v iscc || command -v ISCC || true)}
  [ -z "$ISCC" ] && [ -x "/c/Program Files (x86)/Inno Setup 6/ISCC.exe" ] && ISCC="/c/Program Files (x86)/Inno Setup 6/ISCC.exe"
  if [ -n "$ISCC" ]; then
    echo "== installer (Inno Setup)"
    "$ISCC" //Q "//DAppVersion=$VERSION" "//DSourceDir=$(cygpath -w "$DESK/dist/$APP")" \
      "//O$(cygpath -w "$DESK/dist")" windows/ottercnc.iss
  else
    echo "== no Inno Setup (iscc): zip only"
  fi
  du -sh "dist/$APP" dist/$APP-*.zip "dist/$APP-Setup.exe" 2>/dev/null || true
}

package_linux() {
  echo "== AppImage"
  ARCH=$(uname -m)
  TOOL=${APPIMAGETOOL:-build/appimagetool-$ARCH.AppImage}
  if [ ! -x "$TOOL" ]; then
    curl -fsSL -o "$TOOL" "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-$ARCH.AppImage"
    chmod +x "$TOOL"
  fi
  APPDIR=build/$APP.AppDir
  rm -rf "$APPDIR"
  mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/mime/packages" \
           "$APPDIR/usr/share/icons/hicolor/512x512/apps" "$APPDIR/usr/lib/udev"
  cp -a "dist/$APP" "$APPDIR/usr/lib/ottercnc"
  cp linux/AppRun "$APPDIR/AppRun" && chmod +x "$APPDIR/AppRun"
  cp linux/ottercnc.desktop "$APPDIR/ottercnc.desktop"
  cp linux/ottercnc.desktop "$APPDIR/usr/share/applications/ottercnc.desktop"
  cp linux/ottercnc-mime.xml "$APPDIR/usr/share/mime/packages/ottercnc.xml"
  cp linux/60-ottercnc-shapeoko.rules "$APPDIR/usr/lib/udev/"
  cp icons/ottercnc.png "$APPDIR/ottercnc.png"
  cp icons/ottercnc.png "$APPDIR/usr/share/icons/hicolor/512x512/apps/ottercnc.png"
  rm -f dist/$APP-*.AppImage
  # --appimage-extract-and-run: CI runners have no FUSE
  ARCH=$ARCH "$TOOL" --appimage-extract-and-run --no-appstream "$APPDIR" "dist/$APP-$ARCH.AppImage"
  du -sh "dist/$APP" "dist/$APP-$ARCH.AppImage"
}

package_$OS
echo "== done"
