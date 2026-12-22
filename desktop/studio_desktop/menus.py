"""The native menu bar, as data. Each item's action is one of

  cmd:<id>     a Studio command (tools/studio/js/core/commands.js), run in the page: the same
               command the ribbon, palette and shortcuts run, with the same "why not" refusals
  ws:<id>      switch workspace, then run nothing else
  mcmd:<id>    a machine command: switch to Control first, so the result is in view
  sel:<name>   a standard Cocoa selector sent to the first responder (cut:, copy:, ...)
  app:<name>   a method of the app delegate (open panel, save panel, zoom, machine switch, ...)

Single-key Studio shortcuts (R, C, F, 1..6) are left to the page: a menu key equivalent
without a modifier would swallow typing.
"""
from __future__ import annotations

from typing import NamedTuple

APP = "OtterCNC"  # the app menu and its About/Hide/Quit items
CMD, SHIFT, OPT, CTRL = 1 << 20, 1 << 17, 1 << 19, 1 << 18
SEP = None


class Item(NamedTuple):
    title: str
    action: str = ""
    key: str = ""
    mods: int = CMD
    submenu: tuple | None = None  # ("recent",) | ("machines",) filled at runtime


WORKSPACES = (("control", "Control"), ("machines", "Machines"))  # the app's fixed tabs (jobs are tabs too)


def menubar() -> list[tuple[str, list]]:
    app = [
        Item(f"About {APP}", "app:about", mods=0),
        SEP,
        Item("Settings…", "cmd:studio.view.settings", ","),
        Item("Machine Settings…", "app:machine_settings", mods=0),
        Item("Check for Updates…", "app:check_updates", mods=0),
        Item("Check for Updates at Launch", "app:toggle_update_check", mods=0),
        Item(f"Restart {APP}", "app:restart", mods=0),
        SEP,
        Item("Services", submenu=("services",), mods=0),
        SEP,
        Item(f"Hide {APP}", "sel:hide:", "h"),
        Item("Hide Others", "sel:hideOtherApplications:", "h", CMD | OPT),
        Item("Show All", "sel:unhideAllApplications:", mods=0),
        SEP,
        Item(f"Quit {APP}", "sel:terminate:", "q"),
    ]
    file = [
        Item("New Job", "cmd:studio.file.new", "n"),
        Item("Open File…", "app:open_panel", "o"),
        Item("Open Recent", submenu=("recent",), mods=0),
        Item("Open Job…", "cmd:studio.file.open", "o", CMD | SHIFT),
        SEP,
        Item("Save Job", "cmd:studio.file.save", "s"),
        Item("Save As…", "app:save_panel", "s", CMD | SHIFT),
        SEP,
        Item("Import SVG or DXF…", "app:import_panel", "i"),
        Item("Load G-code Job…", "app:gcode_panel", "l", CMD | SHIFT),
        SEP,
        Item("Close Window", "sel:performClose:", "w"),
    ]
    edit = [
        Item("Undo", "app:undo", "z"),
        Item("Redo", "app:redo", "z", CMD | SHIFT),
        SEP,
        Item("Cut", "sel:cut:", "x"),
        Item("Copy", "sel:copy:", "c"),
        Item("Paste", "sel:paste:", "v"),
        Item("Select All", "sel:selectAll:", "a"),
        SEP,
        Item("Repeat Last Command", "cmd:studio.edit.repeat", mods=0),
        Item("Command Palette…", "cmd:studio.view.palette", "k"),
    ]
    view = [Item(name, f"ws:{wid}", str(i + 1)) for i, (wid, name) in enumerate(WORKSPACES)]
    view += [
        SEP,
        Item("Toggle Left Panel", "cmd:studio.view.browser", "b", CMD | SHIFT),
        Item("Toggle Right Panel", "cmd:studio.view.inspector", "i", CMD | SHIFT),
        Item("Toggle Bottom Panel", "cmd:studio.view.dock", "j"),
        SEP,
        Item("Fit View", "cmd:studio.view.fit", mods=0),
        Item("Home View", "cmd:studio.view.home", mods=0),
        Item("Follow Machine", "mcmd:studio.control.follow", mods=0),
        SEP,
        Item("Zoom In", "app:zoom_in", "="),
        Item("Zoom Out", "app:zoom_out", "-"),
        Item("Actual Size", "app:zoom_reset", "0"),
        SEP,
        Item("Light / Dark Theme", "cmd:studio.view.theme", mods=0),
        Item("Units mm / in", "cmd:studio.view.units", mods=0),
        SEP,
        Item("Enter Full Screen", "sel:toggleFullScreen:", "f", CMD | CTRL),
    ]
    machine = [
        Item("Connect / Disconnect", "mcmd:studio.control.connect", "k", CMD | SHIFT),
        Item("Home", "mcmd:studio.control.home", "h", CMD | SHIFT),
        Item("Unlock", "mcmd:studio.control.unlock", mods=0),
        Item("Re-arm", "mcmd:studio.control.rearm", mods=0),
        SEP,
        Item("STOP (feed hold + reset)", "app:stop", "."),
        SEP,
        Item("Machine", submenu=("machines",), mods=0),
    ]
    window = [
        Item("Minimize", "sel:performMiniaturize:", "m"),
        Item("Zoom", "sel:performZoom:", mods=0),
        SEP,
        Item("Bring All to Front", "sel:arrangeInFront:", mods=0),
    ]
    help_ = [
        Item("AI Assistant…", "cmd:studio.help.assistant", mods=0),
        Item("First-Time Setup…", "cmd:studio.help.firstrun", mods=0),
        Item("Keyboard Shortcuts", "cmd:studio.help.shortcuts", "/", CMD | SHIFT),
        Item("OtterCNC Website", "app:help_website", mods=0),
        Item("Agent API", "app:help_agent", mods=0),
        SEP,
        Item("Show Data Folder in Finder", "app:show_data", mods=0),
        Item("Show Logs in Finder", "app:show_logs", mods=0),
    ]
    return [(APP, app), ("File", file), ("Edit", edit), ("View", view), ("Machine", machine),
            ("Window", window), ("Help", help_)]


def all_actions() -> list[str]:
    out = []
    for _title, items in menubar():
        out += [i.action for i in items if i is not SEP and i.action]
    return out


# Windows and Linux: the same menus in their conventions. No app menu (About goes to Help,
# Settings to File, Quit becomes File > Exit); Cocoa-only items (Services, Hide, Bring All to
# Front, Zoom) are left out; the selectors that remain become app: actions of the shell.
PORTABLE_SEL = {"terminate:": "app:quit", "performClose:": "app:quit", "cut:": "app:cut",
                "copy:": "app:copy", "paste:": "app:paste", "selectAll:": "app:select_all",
                "toggleFullScreen:": "app:fullscreen", "performMiniaturize:": "app:minimize"}
PORTABLE_TITLE = {"Close Window": "Exit", "Show Data Folder in Finder": "Show Data Folder",
                  "Show Logs in Finder": "Show Logs", "Enter Full Screen": "Full Screen"}


def portable_menubar() -> list[tuple[str, list]]:
    out = []
    for title, items in menubar():
        if title == APP:
            continue
        keep = []
        for it in items:
            if it is SEP:
                if keep and keep[-1] is not SEP:
                    keep.append(SEP)
                continue
            if it.submenu and it.submenu[0] == "services":
                continue
            action = it.action
            if action.startswith("sel:"):
                action = PORTABLE_SEL.get(action[4:], "")
                if not action:
                    continue
            keep.append(it._replace(title=PORTABLE_TITLE.get(it.title, it.title), action=action))
        if title == "File":
            keep += [SEP, Item("Settings…", "cmd:studio.view.settings"), Item("Machine Settings…", "app:machine_settings")]
            keep += [Item("Check for Updates…", "app:check_updates"),
                     Item("Check for Updates at Launch", "app:toggle_update_check"),
                     Item(f"Restart {APP}", "app:restart")]
            exit_ = [i for i in keep if i is not SEP and i.title == "Exit"]
            keep = [i for i in keep if i not in exit_] + [SEP] + exit_
        if title == "Help":
            keep += [SEP, Item(f"About {APP}", "app:about")]
        keep = [i for n, i in enumerate(keep) if not (i is SEP and (n == 0 or keep[n - 1] is SEP))]
        while keep and keep[-1] is SEP:
            keep.pop()
        if keep:
            out.append((title, keep))
    return out


def update_item_title(state: str, label: str) -> tuple[str, bool]:
    """The app menu's update item, from the updater's state: (title, enabled)."""
    if state in ("offer", "error") and label:
        return f"Update to {label}…", True
    if state in ("downloading", "verifying", "waiting", "installing"):
        return "Updating…", False
    return "Check for Updates…", True


def portable_actions() -> list[str]:
    out = []
    for _title, items in portable_menubar():
        out += [i.action for i in items if i is not SEP and i.action]
    return out
