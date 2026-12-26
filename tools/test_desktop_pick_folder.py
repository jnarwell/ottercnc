"""POST /api/desktop/pick-folder: the app's own folder chooser for where Haas programs go (haas path
gap 4). In a browser there is none and the page asks for the path instead."""
from agentapi.testing import AGENT, req, sim_app_server


def test_pick_folder_uses_the_apps_chooser_and_is_the_persons(tmp_path):
    with sim_app_server(tmp_path) as (port, app):
        code, d = req(port, "GET", "/api/desktop")
        assert code == 200 and d["pick_folder"] is False
        code, out = req(port, "POST", "/api/desktop/pick-folder", {})
        assert code == 400 and "type the folder" in out["error"]
        asked = []
        app.desktop = {"machine": "simulator", "switch": lambda m: None,
                       "pick_folder": lambda start: asked.append(start) or "/Volumes/USB"}
        assert req(port, "GET", "/api/desktop")[1]["pick_folder"] is True
        assert req(port, "POST", "/api/desktop/pick-folder", {"start": "/Volumes"}) == (200, {"path": "/Volumes/USB"})
        assert asked == ["/Volumes"]
        code, _ = req(port, "POST", "/api/desktop/pick-folder", {}, agent=AGENT)
        assert code == 403 and asked == ["/Volumes"]
        app.desktop["pick_folder"] = lambda start: None     # cancelled
        assert req(port, "POST", "/api/desktop/pick-folder", {}) == (200, {"path": None})
