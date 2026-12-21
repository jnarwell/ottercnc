# dmgbuild settings: the standard drag-to-install window. App left, Applications right, arrow between.
# Run: dmgbuild -s dmg_settings.py -D app=<path to .app> -D bg=<background.tiff> OtterCNC <out.dmg>
import os

app = defines["app"]  # noqa: F821 (dmgbuild injects `defines`)
name = os.path.basename(app)
format = "UDZO"
filesystem = "HFS+"
alias = defines.get("apps_alias")  # noqa: F821 a Finder alias draws the real Applications icon; a symlink can draw a blank one
files = [app] + ([alias] if alias else [])
symlinks = {} if alias else {"Applications": "/Applications"}
icon_locations = {name: (170, 190), "Applications": (470, 190)}
background = defines["bg"]  # noqa: F821
window_rect = ((200, 120), (640, 400))
icon_size = 112
text_size = 13
show_status_bar = show_tab_view = show_toolbar = show_pathbar = show_sidebar = False
default_view = "icon-view"
