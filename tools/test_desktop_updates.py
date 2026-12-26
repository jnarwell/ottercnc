"""GET /api/desktop/updates, POST /api/desktop/updates/check and /auto: Settings > Updates runs the
app's own update check and flips the same switch as its "Check for Updates at Launch" menu item. In a
browser (no app) there are none, and an agent never reaches them."""
from agentapi.testing import AGENT, req, sim_app_server


def test_updates_are_the_apps_and_the_persons(tmp_path):
    with sim_app_server(tmp_path) as (port, app):
        assert req(port, "GET", "/api/desktop")[1]["updates"] is False
        code, out = req(port, "GET", "/api/desktop/updates")
        assert code == 400 and "OtterCNC app" in out["error"]
        assert req(port, "POST", "/api/desktop/updates/check", {})[0] == 400
        st = {"check": True, "checks": 0}
        info = lambda: {"version": "0.1.0", "build": 16, "text": "Version 0.1.0, build 16 (abc)", "check": st["check"],
                        "state": "none", "offered": ""}

        def check():
            st["checks"] += 1
            return {"result": "offer", "version": "0.2.0"}
        app.desktop = {"machine": "simulator", "switch": lambda m: None, "updates": info, "check_updates": check,
                       "set_update_check": lambda on: st.update(check=on)}
        assert req(port, "GET", "/api/desktop")[1]["updates"] is True
        assert req(port, "GET", "/api/desktop/updates") == (200, info())
        assert req(port, "POST", "/api/desktop/updates/check", {}) == (200, {"result": "offer", "version": "0.2.0"})
        code, out = req(port, "POST", "/api/desktop/updates/auto", {"on": False})
        assert code == 200 and out["check"] is False and st["check"] is False
        assert req(port, "POST", "/api/desktop/updates/auto", {"on": "no"})[0] == 400 and st["check"] is False
        for method, path, body in (("GET", "/api/desktop/updates", None), ("POST", "/api/desktop/updates/check", {}),
                                   ("POST", "/api/desktop/updates/auto", {"on": True})):
            code, out = req(port, method, path, body, agent=AGENT)
            assert code == 403 and out.get("human_only") is True
        assert st == {"check": False, "checks": 1}
