# PyInstaller spec for OtterCNC on macOS (OtterCNC.app), Windows (OtterCNC\OtterCNC.exe) and Linux
# (OtterCNC/OtterCNC, packed into an AppImage by build.sh). Run by build.sh, which writes
# build/version.json first. PyInstaller does not cross-compile: build each OS on that OS.
# -*- mode: python -*-
import json
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files

DESK = Path(SPECPATH).resolve()
REPO = DESK.parent
VERSION = json.loads((DESK / "build" / "version.json").read_text())
MAC, WIN = sys.platform == "darwin", sys.platform == "win32"
APP = "OtterCNC"  # the bundle and executable; the code under tools/ keeps its own names for now

# The server code comes from a staged copy with the public export's files, redactions and neutral
# template machine model (stage_tools.py, tools/release): the app carries nothing the public source
# does not, and no tests, test recordings or mock data.
sys.path.insert(0, str(DESK))
import stage_tools  # noqa: E402

STAGE = DESK / "build" / "stage"
staged = stage_tools.stage(STAGE)
for w in staged["warnings"]:
    print(f"stage_tools: WARNING {w}")
TOOLS = STAGE / "tools"

modules, datas = [], []
for p in sorted(x for x in TOOLS.rglob("*") if x.is_file()):
    rel = p.relative_to(TOOLS).as_posix()
    if p.suffix == ".py":
        mod = rel[:-3].replace("/", ".")
        modules.append(mod[: -len(".__init__")] if mod.endswith(".__init__") else mod)
    elif p.suffix.lower() not in (".md", ".lock", ".toml") or rel.startswith(("studio/", "twin/")):
        datas.append((str(p), str(Path(rel).parent)))  # beside the code, where the modules look

# The simulated LinuxCNC control (the Tormach) runs the bridge's own code, which lives outside tools/:
# without it, picking that machine in builds up to 41 failed with no message.
BRIDGE = REPO / "studio-bridge"
modules += [f"studio_bridge.{p.stem}" for p in sorted((BRIDGE / "studio_bridge").glob("*.py")) if p.stem != "__main__"]

# Finder-opened files go in through the delegate; docs for the Help menu. No seed data: a new
# install starts with no machine profile, positions, calibration, jobs or recordings.
datas += [(str(DESK / "studio_desktop" / "bridge.js"), "studio_desktop")]
# Help > Agent API. The internal docs (PRODUCT, UX-SPEC, AGENTS) carry the owner's notes and paths
# and stay out of the bundle; Help > OtterCNC Website covers the rest.
datas += [(str(REPO / "docs" / "API.md"), "docs")]
datas += [(str(DESK / "build" / "version.json"), ".")]
datas += [(str(DESK / "icons" / "ottercnc.png"), "icons")]
if WIN:  # WinForms takes only an .ico for the window icon (a .png throws in System.Drawing.Icon)
    datas += [(str(DESK / "build" / f"{APP}.ico"), "icons")]

# The shell: PyObjC on macOS; pywebview elsewhere (WinForms + Edge WebView2 on Windows, Qt
# WebEngine on Linux). Only the backend in use is bundled.
shell = ["studio_desktop.shell_mac"] if MAC else ["studio_desktop.shell_web", "webview", "webview.menu"]
if WIN:
    shell += ["webview.platforms.winforms", "webview.platforms.edgechromium", "clr_loader", "pythonnet"]
elif not MAC:
    shell += ["webview.platforms.qt", "qtpy", "PyQt6.QtWebEngineWidgets", "PyQt6.QtWebEngineCore",
              "PyQt6.QtWebChannel", "PyQt6.QtNetwork", "PyQt6.QtPrintSupport"]
if not MAC:
    datas += collect_data_files("webview")  # pywebview's own page scripts (js/)
# STEP import (audit 2 A7): build123d and its OpenCascade binding (nanocct) with their native
# libraries; build123d imports IPython at load, so IPython stays in
step_bins, step_hidden = [], []
for pkg in ("build123d", "nanocct", "ocpsvg", "ocp_gordon", "lib3mf"):
    d, b, h = collect_all(pkg)
    datas += d
    step_bins += b
    step_hidden += h
# the Terminal pane (tools/studioapi/terminal.py): the standard library's PTY on macOS and Linux,
# pywinpty (ConPTY, with its native winpty/conpty DLLs) on Windows
term_bins, term_hidden = [], ["fcntl", "termios", "pwd", "pty"] if not WIN else []
if WIN:
    d, b, h = collect_all("winpty")
    datas += d
    term_bins += b
    term_hidden += h + ["winpty"]
excludes = ["pytest", "_pytest", "tkinter", "matplotlib"]
excludes += ["webview"] if MAC else ["objc", "AppKit", "Foundation", "WebKit", "PyObjCTools"]
excludes += [] if WIN else ["clr", "clr_loader", "pythonnet"]
excludes += ["PyQt6", "qtpy"] if (MAC or WIN) else ["webview.platforms.gtk", "webview.platforms.cef", "gi"]

a = Analysis(
    [str(DESK / "studio_main.py")],
    pathex=[str(TOOLS), str(DESK), str(BRIDGE)],
    hiddenimports=sorted(set(modules)) + shell + ["serial.tools.list_ports"] + step_hidden + term_hidden,
    binaries=step_bins + term_bins,
    datas=datas,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
icon = str(DESK / "build" / (f"{APP}.icns" if MAC else f"{APP}.ico" if WIN else f"{APP}.png"))
# UTF-8 whatever the computer's own encoding is: on Windows a machine file with a curly quote stopped the start
exe = EXE(pyz, a.scripts, [("X utf8", None, "OPTION")], exclude_binaries=True, name=APP, console=False,
          argv_emulation=False, target_arch=None, codesign_identity=None, icon=icon,
          entitlements_file=str(DESK / "entitlements.plist") if MAC else None)
coll = COLLECT(exe, a.binaries, a.datas, name=APP)

DOC_TYPES = [
    {"CFBundleTypeName": "OtterCNC Document", "CFBundleTypeRole": "Editor", "LSHandlerRank": "Owner",
     "LSItemContentTypes": ["org.ottercnc.document"], "CFBundleTypeIconFile": f"{APP}.icns"},
    {"CFBundleTypeName": "G-code Program", "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Alternate",
     "LSItemContentTypes": ["org.ottercnc.gcode"]},
    {"CFBundleTypeName": "SVG Drawing", "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Alternate",
     "LSItemContentTypes": ["public.svg-image"]},
    {"CFBundleTypeName": "DXF Drawing", "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Alternate",
     "LSItemContentTypes": ["com.autodesk.dxf"]},
]
app = None if not MAC else BUNDLE(
    coll,
    name=f"{APP}.app",
    icon=str(DESK / "build" / f"{APP}.icns"),
    bundle_identifier="org.ottercnc.OtterCNC",
    version=VERSION["version"],
    info_plist={
        "CFBundleName": APP,
        "CFBundleDisplayName": APP,
        "CFBundleShortVersionString": VERSION["version"],
        "CFBundleVersion": VERSION["build"],
        "LSMinimumSystemVersion": "13.0",
        "LSApplicationCategoryType": "public.app-category.graphics-design",
        "NSHighResolutionCapable": True,
        "NSSupportsAutomaticGraphicsSwitching": True,
        "NSHumanReadableCopyright": "Jamie Marwell and contributors. GPL-3.0-or-later.",
        "NSCameraUsageDescription": "OtterCNC watches the machine through a camera: the live view, "
            "dial and gauge readings during tests, and the session recording.",
        "NSMicrophoneUsageDescription": "OtterCNC listens to the cut: chatter detection, the acoustic "
            "feed governor and the session sound recording.",
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        "CFBundleDocumentTypes": DOC_TYPES,
        "UTExportedTypeDeclarations": [
            {"UTTypeIdentifier": "org.ottercnc.document", "UTTypeDescription": "OtterCNC Document",
             "UTTypeConformsTo": ["public.json", "public.data"],
             "UTTypeTagSpecification": {"public.filename-extension": ["studio"]}},
        ],
        "UTImportedTypeDeclarations": [
            {"UTTypeIdentifier": "org.ottercnc.gcode", "UTTypeDescription": "G-code Program",
             "UTTypeConformsTo": ["public.plain-text"],
             "UTTypeTagSpecification": {"public.filename-extension": ["nc", "gcode", "ngc", "tap"]}},
            {"UTTypeIdentifier": "com.autodesk.dxf", "UTTypeDescription": "DXF Drawing",
             "UTTypeConformsTo": ["public.data"],
             "UTTypeTagSpecification": {"public.filename-extension": ["dxf"]}},
        ],
    },
)
