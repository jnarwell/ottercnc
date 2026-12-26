"""A plan rests on the profile values it read, not on the whole profile file (intent/profile.py
reading, intent/api.py profile_moved). Haas path gap 1: "the machine profile changed since this plan
was solved" appeared at "Writing the program" when the simulator's passive spindle-load fit or a
reconnect wrote the profile between solve and emit, even when nothing the plan used had moved.

    uv run pytest -q test_plan_profile_reads.py
"""
from __future__ import annotations

import shutil

import pytest

from intent import api, emit as E, profile as P

PROFILE = P.seed_shapeoko_4xl()

PART = {
    "name": "reads-part", "stock": {"x": 60, "y": 40, "z": 3.01, "material": "6061"}, "tools": ["102", "201"],
    "defaults": {"tolerance_mm": 0.05, "priority": "time"},
    "features": [{"id": "bore", "kind": "bore", "geometry": {"cx": 30, "cy": 20, "dia": 6.2}, "depth": 1.5}],
}


@pytest.fixture(scope="module")
def solved(tmp_path_factory):
    r = tmp_path_factory.mktemp("machines")
    P.save(PROFILE, r)
    return r, api.solve(PART, r)


def _root_with(tmp_path, src, profile: P.Profile):
    r = tmp_path / "machines"
    shutil.copytree(src, r)
    P.save(profile, r)
    return r


def _edit(profile: P.Profile, key: str, **change) -> P.Profile:
    e = {**profile.params[key], **change}
    return profile.with_param(key, e["value"], e["unit"], e["confidence"], e["sigma"], e["source"], e["date"])


def test_plan_records_what_it_read(solved):
    _, plan = solved
    uses = plan["profile_uses"]
    assert "stiffness_x_n_per_mm" in uses and "cut_force_k_n_per_mm2" in uses and "kind" in uses
    assert "probe_plate_mm" not in uses   # a touch plate's thickness does not plan a bore
    assert plan["profile_fingerprint"] == P.uses_fingerprint(uses)


def test_unread_key_written_leaves_the_plan_writable(solved, tmp_path):
    src, plan = solved
    r = _root_with(tmp_path, src, _edit(PROFILE, "probe_plate_mm", value=19.5, confidence="measured", sigma=0.01))
    assert api.emit(plan, tmp_path / "out", r)


def test_same_value_new_source_or_date_leaves_the_plan_writable(solved, tmp_path):
    """A reconnect writes travel and max rpm again 'read from the control', with no new value."""
    src, plan = solved
    p = _edit(PROFILE, "stiffness_x_n_per_mm", source="read from the control (mtconnect+mdc)", date="2026-12-25")
    assert api.emit(plan, tmp_path / "out", _root_with(tmp_path, src, p))


def test_controller_software_version_leaves_the_plan_writable(solved, tmp_path):
    src, plan = solved
    p = P.Profile(PROFILE.id, PROFILE.name, PROFILE.kind, "Grbl 1.1h", PROFILE.params)
    assert api.emit(plan, tmp_path / "out", _root_with(tmp_path, src, p))


def test_another_materials_row_leaves_the_plan_writable(solved, tmp_path):
    """The passive fit adds a row for a material this plan does not cut."""
    src, plan = solved
    rows = {**PROFILE.value("cut_force_k_n_per_mm2"), "7075|T1": 760.0}
    p = _edit(PROFILE, "cut_force_k_n_per_mm2", value=rows)
    assert api.emit(plan, tmp_path / "out", _root_with(tmp_path, src, p))


def test_a_read_value_that_moved_refuses_and_names_it(solved, tmp_path):
    src, plan = solved
    p = _edit(PROFILE, "stiffness_x_n_per_mm", value=PROFILE.value("stiffness_x_n_per_mm") * 2)
    with pytest.raises(E.EmitRefused, match="profile changed.*stiffness"):
        api.emit(plan, tmp_path / "out", _root_with(tmp_path, src, p))


def test_the_plans_own_material_row_moving_refuses(solved, tmp_path):
    src, plan = solved
    rows = {**PROFILE.value("cut_force_k_n_per_mm2"), "6061|201": 900.0}
    p = _edit(PROFILE, "cut_force_k_n_per_mm2", value=rows)
    with pytest.raises(E.EmitRefused, match="profile changed.*cutting force"):
        api.emit(plan, tmp_path / "out", _root_with(tmp_path, src, p))


def test_first_row_for_a_material_is_a_read():
    """A tool with no row of its own borrows the first row of the same material (model.cut_k): a
    row appearing for that material changes the plan, so it is a read."""
    rows = {"1018|201": 2100.0}
    with P.reading() as reads:
        t = P._Rows("cut_force_k_n_per_mm2", rows)
        assert P.first_row(t, "6061|") is None
    a = P.uses(PROFILE, P.reads_list(reads))
    b = P.uses(_edit(PROFILE, "cut_force_k_n_per_mm2", value={**PROFILE.value("cut_force_k_n_per_mm2"), "6061|T1": 714.3}),
               P.reads_list(reads))
    c = P.uses(_edit(PROFILE, "cut_force_k_n_per_mm2", value={**PROFILE.value("cut_force_k_n_per_mm2"), "7075|T1": 714.3}),
               P.reads_list(reads))
    assert a["cut_force_k_n_per_mm2"] == c["cut_force_k_n_per_mm2"]   # the first 6061 row is still 6061|201
    assert P.uses(PROFILE, [("first", "cut_force_k_n_per_mm2", "6061|")]) == \
        P.uses(_edit(PROFILE, "cut_force_k_n_per_mm2", value={"6061|201": 750.0, "6061|T1": 1.0}), [("first", "cut_force_k_n_per_mm2", "6061|")])
    assert P.uses(PROFILE, [("first", "cut_force_k_n_per_mm2", "7075|")]) != \
        P.uses(_edit(PROFILE, "cut_force_k_n_per_mm2", value={"7075|T1": 1.0}), [("first", "cut_force_k_n_per_mm2", "7075|")])
    assert b  # the 6061|T1 row is behind 6061|201, so the first 6061 row is unchanged too


def test_a_plan_from_before_reads_falls_back_to_the_whole_profile(solved, tmp_path):
    src, plan = solved
    old = {k: v for k, v in plan.items() if k not in ("profile_reads", "profile_uses", "plan_id")}
    old["profile_fingerprint"] = api._fingerprint(PROFILE)
    old["plan_id"] = api.plan_fingerprint(old)
    assert api.profile_moved(old, PROFILE) is None
    p = _edit(PROFILE, "probe_plate_mm", value=19.5)
    assert api.profile_moved(old, p) == []


# The writes in the failing walk's history (ottercnc-guide-mb261rml, 2026-12-25), replayed on a
# profile with no cutting-force rows yet, as a newly added Haas has.
EMPTY_K = _edit(PROFILE, "cut_force_k_n_per_mm2", value={}, confidence="default", sigma=None)


@pytest.fixture(scope="module")
def fresh(tmp_path_factory):
    r = tmp_path_factory.mktemp("fresh")
    P.save(EMPTY_K, r)
    return r, api.solve(PART, r)


def test_reconnect_marks_travel_measured_with_the_same_value(fresh, tmp_path):
    """'learned on connect': travel read from the control, same value, confidence and sigma new."""
    src, plan = fresh
    p = _edit(EMPTY_K, "travel_x_mm", confidence="measured", sigma=0.0, source="read from the control", date="2026-12-25")
    assert api.emit(plan, tmp_path / "out", _root_with(tmp_path, src, p))


def test_first_cutting_force_row_of_another_material_leaves_the_plan_writable(fresh, tmp_path):
    """The 'rests on default values' warning reads whether the table is empty: words, not the program."""
    src, plan = fresh
    p = _edit(EMPTY_K, "cut_force_k_n_per_mm2", value={"7075|T1": 900.0}, confidence="estimated")
    assert api.emit(plan, tmp_path / "out", _root_with(tmp_path, src, p))


def test_first_cutting_force_row_of_this_material_refuses(fresh, tmp_path):
    """A 6061 row is what a tool without its own row plans on (model.cut_k): the program would change."""
    src, plan = fresh
    p = _edit(EMPTY_K, "cut_force_k_n_per_mm2", value={"6061|T1": 714.3}, confidence="estimated")
    with pytest.raises(E.EmitRefused, match="cutting force"):
        api.emit(plan, tmp_path / "out", _root_with(tmp_path, src, p))
