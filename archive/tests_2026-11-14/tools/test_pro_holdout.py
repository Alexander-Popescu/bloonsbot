"""``tools/pro_holdout.py``: held-out checks 1 and 3 of ``docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md`` section 6
(brief B5) on a synthetic dataset whose distances and coverage are computed by hand below.

Synthetic matches (records in the shape of ``tests/trace/test_dataset_tables.py::_record``; map ``synth``, no winner,
so every row weighs 0.5; slot 0 ranked 5, slot 1 unranked):

* m1 / m2 / m3: slot 0 (left) places a DartMonkey at (100, 100) / (104, 100) / (108, 100); m3 also a BananaFarm at
  (200, 300); slot 1 (right, unranked) a TackTower at (50, 50). Slot 0 rushes in round 2 with cash 500 / 1000 / 1500
  at income 250.
* m4: both players unranked, no placement, slot 0 rushes with cash 500.

Check 1 (stub geometry: circles of radius 8, so the clustering radius is the 10 px floor; min support 1, min matches
2; base book: left DartMonkey (40, 40), BananaFarm (200, 280)). Every match is in a ZOMG room (pro, the default
gate); with the optional rank filter (``rank_max=100``) m4 and every TackTower are out.

* fold m1: training DartMonkeys (104, 100) + (108, 100) -> one cluster, centre (106, 100) -> distance 6;
* fold m2: (100, 100) + (108, 100) -> (104, 100) -> 0;
* fold m3: (100, 100) + (104, 100) -> (102, 100) -> 6; its BananaFarm has no training row -> base (200, 280) -> 20.
* pooled [0, 6, 6, 20]: median 6, p90 6 + 0.7 x 14 = 15.8, within 8 px 3 / 4, within 20 px 4 / 4, pass.
* against the base book alone: DartMonkeys hypot(60, 60), hypot(64, 60), hypot(68, 60), the farm 20.

Check 3 (the lenient preset, slack_frac 0.15; ``rush_income_mult`` = p75 of the training rushes' cash / income):

* fold m1: training ratios [4, 6] -> 5.5; 500 <= 5.5 x 250 x 1.15 covered;
* fold m2: [2, 6] -> 5.0; 1000 <= 1437.5 covered;
* fold m3: [2, 4] -> 3.5; 1500 > 1006.25 not covered;
* coverage 2 / 3; spread (5.5 - 3.5) / 5.0 = 0.4; refused (coverage < 0.85, spread > 0.20).
"""

from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path

import pytest

from bloonsim.maps_ai import probook as PB
from bloonsim.trace import dataset as DS

_TOOL = Path(__file__).resolve().parents[2] / "tools" / "pro_holdout.py"
_spec = importlib.util.spec_from_file_location("_t_pro_holdout", _TOOL)
PH = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(PH)

LEFT_ROUTE = [(20.0, 40.0), (20.0, 280.0), (220.0, 280.0)]
RIGHT_ROUTE = [(220.0, 40.0), (220.0, 280.0), (20.0, 280.0)]
DM, BF, TT = "DartMonkey", "BananaFarm", "TackTower"
BASE = {"version": 1, "fingerprint": "base", "strategy": "meta", "params": {}, "priority": "horizon", "refs": [],
        "maps": {"synth": {"left": {DM: [[40.0, 40.0]], BF: [[200.0, 280.0]]}, "right": {DM: [[200.0, 200.0]]}}}}


class StubGeometry:
    """Circles of radius ``r`` inside the 240 x 320 side; no mask; routes from polylines."""

    fingerprint = "stub"

    def __init__(self, radius=8.0):
        self._routes = {("synth", "left"): [PB.polyline_route(LEFT_ROUTE)],
                        ("synth", "right"): [PB.polyline_route(RIGHT_ROUTE)]}
        self.r = radius

    def radius(self, tower):
        return self.r

    def routes(self, map_name, side):
        return self._routes[(map_name, side)]

    def allows(self, map_name, side, tower, x, y):
        return self.r <= x < 240 - self.r and self.r <= y < 320 - self.r

    def fits(self, map_name, side, tower, x, y, standing):
        return self.allows(map_name, side, tower, x, y) and all(
            math.hypot(x - p[0], y - p[1]) >= 2 * self.r for _, p in standing)


def _send(p, tick, r, dt, *, cash, income=250.0, bloon="Yellow", cost=75.0, eco=3.0, wid=0):
    return {"tick": tick, "p": p, "r": r, "dt": dt, "bloonset": f"{bloon}Group1", "bloon": bloon, "count": 5,
            "interval": 0.1, "camo": False, "regen": False, "cost": cost, "eco": eco, "arrive": tick + 1,
            "head": tick + 1, "end": tick + 60, "queue_pos": 0, "wave_id": wid, "cash_before": cash,
            "income_before": income}


def _record(mid, placements, rush_cash, ranks=(5, None), room="ZOMG Superdome"):
    """``placements``: (slot, tower, x, y); slot 0 rushes 10 Yellows (750) in round 2 holding ``rush_cash``; played
    in ``room`` (a pro arena room by default)."""
    sends = [_send(0, 1600 + 20 * i, 2, 100 + 20 * i, cash=rush_cash, wid=i) for i in range(10)]
    sends += [_send(1, 400, 1, 40, cash=500.0, bloon="Red", cost=25.0, eco=1.0, wid=50)]
    sends.sort(key=lambda s: s["tick"])
    actions = []
    ords = {0: 0, 1: 0}
    for i, (slot, tower, x, y) in enumerate(placements):
        actions.append({"tick": 500 + 10 * i, "p": slot, "r": 1, "dt": 140 + 10 * i, "type": "PlaceTower",
                        "tower": ords[slot], "tower_type": tower, "x": x, "y": y})
        ords[slot] += 1
    rs = {str(p): {"1": {"tick": 360, "cash": 900.0, "income": 250.0, "lives": 150, "board_spent": 0, "towers": 0,
                         "farms": 0},
                   "2": {"tick": 1500, "cash": 700.0, "income": 250.0, "lives": 150, "board_spent": 500, "towers": 1,
                         "farms": 0}} for p in (0, 1)}
    return {
        "schema": DS.SCHEMA, "schema_version": DS.SCHEMA_VERSION, "match_id": mid, "kind": "battles_tv",
        "map": "synth", "sides": ["left", "right"], "mode": "Arena", "ruleset": "Default", "rules": [],
        "room": {"name": room, "icon": ""} if room else None,
        "spectating": True, "tick_offset": 1, "ticks": [1, 4000],
        "players": [{"slot": s, "side": ("left", "right")[s], "towers": [DM, BF, TT], "powers": [],
                     "name": f"p{s}", "rank": ranks[s]} for s in (0, 1)],
        "rounds": [{"round": 1, "start": [360, 360]}, {"round": 2, "start": [1500, 1500]}],
        "series": {"0": [], "1": []}, "round_state": rs,
        "lives": {"0": [[1, 150]], "1": [[1, 150]]},
        "actions": actions, "sends": sends, "counts": {"0": {}, "1": {}},
        "result": {"final_lives": [150, 150], "final_round": 2, "winner": None, "ended": "trace_end", "leader": 0},
        "derive_notes": [], "fingerprint": {"inputs_sha256": "x", "actions_sha256": "y", "sends_sha256": "z"},
        "source": {"trace": mid + ".btrace", "format_version": 3},
    }


RECS = [
    _record("m1", [(0, DM, 100.0, 100.0), (1, TT, 50.0, 50.0)], 500.0),
    _record("m2", [(0, DM, 104.0, 100.0), (1, TT, 50.0, 50.0)], 1000.0),
    _record("m3", [(0, DM, 108.0, 100.0), (0, BF, 200.0, 300.0), (1, TT, 50.0, 50.0)], 1500.0),
    _record("m4", [], 500.0, ranks=(None, None)),
]
KW = {"min_support": 1.0, "min_matches": 2}


def test_book_distances_are_the_hand_computed_ones():
    b = PH.book_holdout(RECS, StubGeometry(), BASE, rank_max=100, **KW)
    assert b["matches"] == ["m1", "m2", "m3"]  # m4 has no ranked player
    got = {(e["match_id"], e["tower"]): e["dist"] for e in b["rows"]}
    assert got == {("m1", DM): 6.0, ("m2", DM): 0.0, ("m3", DM): 6.0, ("m3", BF): 20.0}  # no unranked TackTower
    src = {(e["match_id"], e["tower"]): (e["source"], e["spot"]) for e in b["rows"]}
    assert src[("m1", DM)] == ("data", [106.0, 100.0]) and src[("m3", DM)] == ("data", [102.0, 100.0])
    assert src[("m3", BF)] == ("book", [200.0, 280.0])
    s = b["stats"]
    assert (s["n"], s["median"], s["within_median_tol"], s["within_p90_tol"], s["pass"]) == (4, 6.0, 0.75, 1.0, True)
    assert s["p90"] == pytest.approx(15.8)
    assert b["by_source"]["data"]["n"] == 3 and b["by_source"]["book"]["median"] == 20.0
    assert b["by_key"]["synth/left/DartMonkey"]["median"] == 6.0 and b["uncovered"] == 0
    assert [f["stats"]["n"] for f in b["folds"]] == [1, 1, 2] and all(f["train_matches"] == 2 for f in b["folds"])
    assert [f["pro_spots"] for f in b["folds"]] == [2, 2, 2]  # the DartMonkey cluster (left) and its mirror (right)
    # the base book alone: (40, 40) for every DartMonkey, (200, 280) for the farm
    base = [e["baselines"]["base"] for e in sorted(b["rows"], key=lambda e: (e["match_id"], e["tower"]))]
    assert base == pytest.approx([math.hypot(60, 60), math.hypot(64, 60), 20.0, math.hypot(68, 60)])
    assert b["baselines"]["base"]["pro_smaller"] is True
    # the design's threshold (support 2 in 2 matches) makes nothing pro from two 0.5-weight rows: the base book
    plain = PH.book_holdout(RECS, StubGeometry(), BASE, rank_max=100)
    assert [e["dist"] for e in plain["rows"] if e["tower"] == DM] == pytest.approx(
        [math.hypot(60, 60), math.hypot(64, 60), math.hypot(68, 60)])
    assert plain["baselines"]["base"]["pro_smaller"] is False


def test_book_default_room_gate_scores_the_unranked_player():
    """[pro-rooms] The default: every player of a pro-room match, ranked or not (the book is built without its own
    rank filter); a Ceramic-room or roomless copy of a match never enters, ``pro_rooms=None`` lets it in."""
    b = PH.book_holdout(RECS, StubGeometry(), BASE, **KW)
    assert b["matches"] == ["m1", "m2", "m3", "m4"]
    tt = [e for e in b["rows"] if e["tower"] == TT]
    assert [e["dist"] for e in tt] == [0.0, 0.0, 0.0] and {e["source"] for e in tt} == {"data"}
    assert b["by_key"]["synth/right/TackTower"]["n"] == 3
    assert sorted(e["dist"] for e in b["rows"]) == [0.0, 0.0, 0.0, 0.0, 6.0, 6.0, 20.0]
    low = [_record("c1", [(0, DM, 100.0, 100.0)], 500.0, ranks=(None, None), room="Ceramic Crucible"),
           _record("c2", [(0, DM, 120.0, 100.0)], 500.0, ranks=(None, None), room=None)]
    assert PH.kept_matches(RECS + low)[0] == PH.kept_matches(RECS)[0]
    assert [r["match_id"] for r in PH.kept_matches(low, pro_rooms=None)[0]] == ["c1", "c2"]
    assert PH.kept_matches(RECS, 100)[1] == {"m1": (0,), "m2": (0,), "m3": (0,)}


def test_nearest_and_uncovered():
    assert PH.nearest(BASE, "synth", "left", DM, 43.0, 44.0) == (5.0, 0, [40.0, 40.0])
    assert PH.nearest(BASE, "synth", "left", TT, 0.0, 0.0) is None
    assert PH.nearest(BASE, "other", "left", DM, 0.0, 0.0) is None
    b = PH.book_holdout(RECS, StubGeometry(), {"maps": {}}, baselines={}, rank_max=100, **KW)
    assert b["uncovered"] == 1 and b["covered"] == 3  # the farm: no spot of its type without a base book
    assert PH.stats([])["median"] is None


def test_priors_coverage_is_the_hand_computed_one():
    res = PH.priors_holdout(RECS, rank_max=100)
    assert list(res) == ["Arena/Default"]
    g = res["Arena/Default"]
    assert g["matches"] == 3 and g["slack_frac"] == pytest.approx(0.15)
    assert [f["params"]["rush_income_mult"] for f in g["folds"]] == pytest.approx([5.5, 5.0, 3.5])
    assert [f["covered"] for f in g["folds"]] == [1, 1, 0]
    assert (g["rushes"], g["covered"]) == (3, 2) and g["coverage"] == pytest.approx(2 / 3)
    assert g["spread"]["rush_income_mult"] == pytest.approx(0.4)
    assert len(g["verdict"]) == 2 and g["verdict"][0].startswith("coverage 0.667")
    # without the rank filter (the default) m4 (unranked, ratio 2) is a fold too
    every = PH.priors_holdout(RECS)["Arena/Default"]
    assert every["matches"] == 4 and every["rushes"] == 4
    # a Ceramic-room match is never a fold
    low = _record("c1", [], 500.0, ranks=(None, None), room="Ceramic Crucible")
    low["players"][1]["name"] = "someone else"  # another match, not a second recording of m4 (DT.duplicates)
    assert PH.priors_holdout(RECS + [low])["Arena/Default"]["matches"] == 4


def test_cli_writes_markdown_and_json_and_says_the_filter(tmp_path, capsys):
    from bloonsim.trace.dataset_tables import PRO_ROOM_WORDS

    ds = tmp_path / "ds"
    ds.mkdir()
    (ds / DS.MATCHES).write_text("".join(json.dumps(r) + "\n" for r in RECS), encoding="utf-8")
    argv = ["--dataset", str(ds), "--min-support", "1", "--min-matches", "2"]
    assert PH.main(argv + ["--rank-max", "100"], geo=StubGeometry(), base=BASE, baselines={"base": BASE}) == 0
    out = capsys.readouterr().out
    assert f"Match filter: pro arena rooms ({PRO_ROOM_WORDS})" in out and "rank <= 100" in out
    assert "--all-rooms" not in out
    rep = json.loads((ds / "pro_holdout.json").read_text(encoding="utf-8"))
    assert rep["filter"] == {"pro_rooms": PRO_ROOM_WORDS, "rank_max": 100, "all_ranks": False}
    assert rep["book"]["stats"]["median"] == 6.0 and rep["priors"]["Arena/Default"]["covered"] == 2
    assert rep["players"] == {"human_matches": 4, "room_matches": 4, "ranked": 3, "unranked": 5, "top": 3}
    assert (ds / "pro_holdout.md").read_text(encoding="utf-8").startswith("# Pro hold-out validation")
    # the default: rooms only, no rank line
    assert PH.main(argv + ["--md", str(tmp_path / "d.md"), "--json", str(tmp_path / "d.json")],
                   geo=StubGeometry(), base=BASE, baselines={"base": BASE}) == 0
    text = (tmp_path / "d.md").read_text(encoding="utf-8")
    assert "Match filter: pro arena rooms" in text and "Player filter" not in text
    assert json.loads((tmp_path / "d.json").read_text(encoding="utf-8"))["filter"]["rank_max"] is None
    md = tmp_path / "all.md"
    assert PH.main(argv + ["--all-rooms", "--md", str(md), "--json", str(tmp_path / "all.json")],
                   geo=StubGeometry(), base=BASE, baselines={"base": BASE}) == 0
    text = md.read_text(encoding="utf-8")
    assert "`--all-rooms` was used" in text and "plumbing, not pro evidence" in text
    assert json.loads((tmp_path / "all.json").read_text(encoding="utf-8"))["filter"]["pro_rooms"] is None
    empty = tmp_path / "empty"
    empty.mkdir()
    assert PH.main(["--dataset", str(empty)], geo=StubGeometry(), base=BASE, baselines={}) == 1
