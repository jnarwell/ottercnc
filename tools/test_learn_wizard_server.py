"""Server side of the Learn wizard rebuild: the prerequisite read stays in the plan and comes first,
a stored plan is made again when the plan rules change, and Equipment on hand reaches every machine."""
import pytest

from learn import catalog
from learn import profile as P
from learn import programme as PG
from studioapi import tester_plan as TP


@pytest.fixture
def router(tmp_path):
    P.create_machine("r1", "Router", "router", "Grbl 1.1f", tmp_path)
    return tmp_path


def test_a_prerequisite_with_nothing_left_to_fill_is_still_recommended_until_it_runs(router, monkeypatch):
    real = PG.score

    def no_value_for_the_read(prof, state, t, today=None):
        row = real(prof, state, t, today)
        return {**row, "value": 0.0, "score": 0.0} if t.id == "controller-settings" else row

    monkeypatch.setattr(PG, "score", no_value_for_the_read)
    prof, st = P.load_profile("r1", router), PG.load_state("r1", router)
    assert "controller-settings" in [r["id"] for r in PG.recommend(prof, st)]
    PG.save_state({**st, "tests": {**st["tests"], "controller-settings": {"status": "done", "date": P.today()}}}, router)
    st = PG.load_state("r1", router)
    assert "controller-settings" not in [r["id"] for r in PG.recommend(prof, st)]


def test_only_prerequisites_are_kept_at_zero_value(router, monkeypatch):
    monkeypatch.setattr(PG, "score", lambda prof, state, t, today=None: {"id": t.id, "value": 0.0, "score": 0.0, "status": "never",
                                                                          "blocked_by": [], "cost": 1.0})
    ids = {r["id"] for r in PG.recommend(P.load_profile("r1", router), PG.load_state("r1", router))}
    needed = {p for t in catalog.for_kind("router", "Grbl 1.1f") for p in t.prereqs}
    assert ids == needed


def _t(i, **kw):
    return {"id": i, "title": i, "minutes": 5, "risk": "none", "cuts_metal": False, "blocked_by": [], "missing_equipment": [],
            "score": 1.0, "status": None, "equipment": [], **kw}


def test_the_read_comes_first_even_when_another_test_scores_higher():
    tests = [_t("travel-check", score=9.0), _t("controller-settings", score=0.0), _t("lost-motion-x", blocked_by=["controller-settings"])]
    chosen = TP.pick_tests(tests, {"role": "hobbyist", "experience": "new", "probing": ["none"]})
    assert chosen[0]["id"] == "controller-settings"
    assert [t["id"] for t in chosen].index("lost-motion-x") > 0


def test_a_done_read_is_not_put_first():
    tests = [_t("travel-check", score=9.0), _t("controller-settings", status="done")]
    chosen = TP.pick_tests(tests, {"role": "hobbyist"})
    assert [t["id"] for t in chosen] == ["travel-check"]


def test_plan_version_is_part_of_the_stored_plan_key(monkeypatch):
    a = TP._intake_sha({"role": "hobbyist"})
    monkeypatch.setattr(TP, "PLAN_VERSION", TP.PLAN_VERSION + 1)
    assert TP._intake_sha({"role": "hobbyist"}) != a


@pytest.fixture
def server(tmp_path, monkeypatch):
    from agentapi.testing import sim_app_server
    monkeypatch.setenv("STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    with sim_app_server(tmp_path) as (port, app):
        import shutil
        app.machines_root = tmp_path / "machines"
        shutil.copytree(P.MACHINES_ROOT, app.machines_root)
        yield port, app


def test_equipment_on_hand_reaches_every_machine(server):
    from agentapi.testing import req
    port, app = server
    code, s = req(port, "POST", "/api/studio/machines", {"from": "this-server"})
    assert code == 200
    mid = s["added"]
    code, _ = req(port, "POST", "/api/studio/settings", {"equipment": ["dial_indicator", "camera"]})
    assert code == 200
    assert set(PG.load_state(mid, app.machines_root)["equipment_owned"]) >= {"dial_indicator", "camera"}
    req(port, "POST", "/api/studio/settings", {"equipment": ["camera"]})
    assert "dial_indicator" not in PG.load_state(mid, app.machines_root)["equipment_owned"]
