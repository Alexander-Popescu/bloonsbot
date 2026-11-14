"""[overhaul v2] The match reading's planner side (tools/match_reading.py): the "## Planner" section from the decision
records' ``plan`` key and ``plan:`` lines, the loop's enactor guard from lat.jsonl, the "enactment" class, and the
m15 session (two fix actions at equal ticks crashed ``verdicts``) read end to end.
"""

from __future__ import annotations

import importlib.util
import time
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[2] / "tools" / "match_reading.py"
_spec = importlib.util.spec_from_file_location("_t_match_reading_plan", _TOOL)
MR = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(MR)


def _rec(tick, rnd, cash, lives, *, plan=None, orders=()):
    r = {"type": "decision", "ids": {"decision_id": f"t{tick}", "tick": tick},
         "state": {"tick": tick, "round": rnd, "me": {"cash": cash, "lives": lives}, "them": {"lives": 150}},
         "thinks": [], "candidates": [], "options": [], "events": [], "orders": list(orders),
         "choices": {"emitted": [], "holds": [], "eco_held": "", "held": []}, "status": {}}
    if plan is not None:
        r["plan"] = plan
    return r


def _plan(chosen, V, V_hold, refusals=()):
    return {"chosen": chosen, "V": V, "V_hold": V_hold, "horizon": 0, "forks": 96, "wall_ms": 412.0,
            "cache_hits": 3, "refusals": list(refusals)}


def _session():
    dec = [{"type": "header", "match": {"side": 0, "map": "cards"}, "compute": {}},
           _rec(7200, 7, 369, 150, plan={**_plan("up:Engin#239.0->21", 0.61, 0.42,
                                                 ["inv.a: refused new:Bloonchipper $600: farms 1/2 below pro p50 2/3 "
                                                  "at r7, hold loses 4 <= 10",
                                                  {"rule": "inv.e", "label": "new:MonkeyAce", "line": "inv.e: ..."}]),
                                         "horizon": 7800},
                orders=["t7200 r7 plan: 9 candidates, 7 forked, H t7800 (600), 96 forks 412 ms",
                        "t7200 r7 plan: chose up:Engin#239.0->21 $500 V 0.610"]),
           _rec(7800, 7, 120, 150, plan={**_plan("farm:place", 0.55, 0.50), "horizon": 8400}),
           _rec(9000, 8, 40, 120, plan={**_plan({"label": "new:Bloonchipper", "kind": "new"}, 0.30, 0.20,
                                                [{"rule": "inv.e", "label": "new:Bloonchipper",
                                                  "line": "inv.e: refused new:Bloonchipper $600: up:Bloonc holds"}]),
                                         "horizon": 9600},
                orders=["t9000 r8 plan: fidelity: hold reads dead at t9400, no bloon leaked in 600 ticks"]),
           _rec(9600, 8, 10, 60), _rec(10200, 9, 0, 0)]
    lat = [{"seq": 1, "decision_id": "t7200", "tick": 7200, "round": 7, "guard_refused": 0},
           {"seq": 2, "decision_id": "t9000", "tick": 9000, "round": 8, "guard_refused": 2,
            "guard": ["t9000 d2 guard: refused PlaceTower(Bloonchipper) (no plan token)"]}]
    return {"dir": "synthetic", "id": "synthetic", "block": {"slot": 0}, "summary": {}, "slot": 0,
            "trace_name": None, "trace": None, "latency": lat, "decision": dec, "actuation": [], "paths": {},
            "armed": True, "dry_run": False}


def test_planner_view_and_section_on_a_synthetic_log():
    sess = _session()
    P = MR.planner_view({"session": sess})
    assert [x["tick"] for x in P["rows"]] == [7200, 7800, 9000]
    r0, _r1, r2 = P["rows"]
    assert (r0["round"], r0["cash"], r0["chosen"], r0["kind"], r0["V"], r0["V_hold"], r0["horizon"]) == \
        (7, 369, "up:Engin#239.0->21", "tier", 0.61, 0.42, 7800)
    assert r0["refusals"] == [("inv.a", "new:Bloonchipper"), ("inv.e", "new:MonkeyAce")]
    assert r2["chosen_refused"] and r2["guard_refused"] == 2 and r2["kind"] == "new"
    assert P["refusals"] == {"inv.a": 1, "inv.e": 2} and P["guard_refused"] == 2
    by = {b["round"]: b for b in P["rounds"]}
    assert by[7]["kinds"] == {"tier": 1, "economy": 1} and by[8]["kinds"] == {"new": 1}
    assert by[8]["fidelity"] == ["fidelity: hold reads dead at t9400, no bloon leaked in 600 ticks"]
    L: list[str] = []
    MR._md_planner({"planner": P}, L)
    md = "\n".join(L)
    assert "## Planner" in md and "refusals by rule: inv.e x2, inv.a" in md
    assert "| t7200 | 7 | $369 | up:Engin#239.0->21 | tier | 0.610 | 0.420 | t7800 | 96 | 412 | " \
           "inv.a: new:Bloonchipper; inv.e: new:MonkeyAce |  |" in md
    assert "new:Bloonchipper (refused) | new |" in md
    assert "* Round 7: chosen economy 1, tier 1; refusals inv.a, inv.e." in md
    assert "t9000 d2 guard: refused PlaceTower(Bloonchipper) (no plan token)" in md
    assert MR.plan_line("t7200 r7 plan: chose up:Engin#239.0->21 $500 V 0.610")["kind"] == "chose"
    assert MR.plan_line("t7200 r7 scan: the board loses 3 of 150 lives") is None


def test_a_loss_with_guard_refusals_is_enactment():
    R = MR.read_logs(_session())
    assert R["result"] == "loss"
    C = R["classification"]
    assert C["class"] == "enactment", C
    assert any("guard refused 2" in e for e in C["evidence"]["enactment"])
    assert any("new:Bloonchipper was refused by inv.e" in e for e in C["evidence"]["enactment"])
    md = MR.markdown(R)
    assert "Class: **enactment** (from logs only)." in md and "## Planner" in md


def test_an_old_log_reads_no_planner_record():
    sess = _session()
    for r in sess["decision"]:
        r.pop("plan", None)
        r["orders"] = []
    sess["latency"] = [{"seq": 1, "decision_id": "t7200", "tick": 7200}]
    R = MR.read_logs(sess)
    assert R["planner"]["rows"] == [] and R["classification"]["class"] != "enactment"
    assert "No planner record and no guard refusal" in MR.markdown(R)


def test_m15_session_reads_without_a_crash():
    from tests.conftest import game_data_path

    sd = game_data_path("live_sessions/e10_match15_ceramic")
    if not (sd / "summary.json").is_file():
        pytest.skip("game_data/live_sessions/e10_match15_ceramic not present")
    lines: list[str] = []
    t0 = time.monotonic()
    # the logs alone: the verdicts path that crashed (fix:scan actions at equal ticks) runs the same; the trace
    # pass (FieldScan over every frame) alone takes ~80 s, over the 60 s test cap
    assert MR.main(["--session", str(sd), "--no-sim", "--no-trace"], out=lines.append) == 0
    assert time.monotonic() - t0 < 60.0
    text = lines[0]
    assert "## 7. Verdicts vs reality" in text and "## Planner" in text
    assert "No planner record" in text  # a pre-v2 log
