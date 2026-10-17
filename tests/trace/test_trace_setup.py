"""Self-describing traces: the ``setup`` record (format v2), eager name tables, v1 compatibility, mode / ruleset
resolution, the bloon-path map fit for v1 traces, and the diff CLI using the recorded configuration."""

from __future__ import annotations

import io
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from bloonsim.trace import format as F
from bloonsim.trace.diff import main as diff_main
from bloonsim.trace.diff import rect_usable, rect_xform
from bloonsim.trace.reader import Trace
from bloonsim.trace.setup import infer_map, resolve_map_name, resolve_mode_ruleset, trace_setup
from bloonsim.trace.view import Names
from bloonsim.trace.writer import TraceWriter

REAL_TRACE = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/"
                  "btdb_20261016_234936_p95937_m1.btrace")
RULES_ASSAULT = ["Default/Default", "Difficulty/Medium", "Modes/Assault", "Modes/FreePowerups", "Modes/BoostsOnly"]
RECT = {"rect0_a": 16.0, "rect0_b": 256.0, "rect0_c": 0.0, "rect0_d": 320.0,
        "rect1_a": 256.0, "rect1_b": 496.0, "rect1_c": 0.0, "rect1_d": 320.0}


def _frame(slot: int, tick: int, bloons: list[dict] = (), towers: list[dict] = ()) -> list[tuple[int, dict]]:
    recs: list[tuple[int, dict]] = [
        (F.R_FRAME, {"slot": slot, "tick": tick, "recorded_every": 1, "n_bloons": len(bloons),
                     "n_towers": len(towers)}),
        (F.R_PLAYER, {"cash": 650.0, "lives": 150}),
        (F.R_ROUND, {"round": 0}),
    ]
    recs += [(F.R_BLOON, b) for b in bloons]
    recs += [(F.R_TOWER, t) for t in towers]
    recs.append((F.R_FRAME_END, {"slot": slot, "tick": tick}))
    return recs


def _setup(slot: int, side: int, **kw) -> dict:
    d = {"slot": slot, "side": side, "game_mode": 0, "game_type": 1, "difficulty": 1, "map": "park",
         "rules": RULES_ASSAULT, "towers": ["DartMonkey", "TackTower", "BananaFarm"],
         "powers": ["TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes"]}
    d.update(kw)
    return d


def _write(path: Path, *, version: int | None = None, setups: list[dict] = (), towers0: list[str] | None = None,
           frames: list[list[tuple[int, dict]]] = (), late_names: list[str] | None = None) -> None:
    extra = {} if version is None else {"version": version}
    with TraceWriter(path, header_extra=extra, chunk_bytes=128) as w:
        w.record(F.R_MATCH, {"match_index": 1, "local_slot": 0, **RECT})
        w.record(F.R_TYPENAMES, {"category": F.CAT_TOWERS, "names": towers0 or ["BananaFarm", "DartMonkey"]})
        w.record(F.R_TYPENAMES, {"category": F.CAT_POWERS, "names": ["TowerPower_Boost"]})
        for s in setups:
            w.record(F.R_SETUP, s)
        for fr in frames:
            w.records(fr)
        if late_names is not None:  # the engine's list grew: re-sent, longer, after some frames
            w.record(F.R_TYPENAMES, {"category": F.CAT_TOWERS, "names": late_names})
            w.records(_frame(0, 99))


# ------------------------------------------------------------------------------------------------------------------
def test_setup_record_round_trip(tmp_path):
    p = tmp_path / "v2.btrace"
    _write(p, setups=[_setup(0, 0), _setup(1, 1, map="swan_lake", towers=["NinjaMonkey"], powers=[])],
           frames=[_frame(0, 0), _frame(1, 0)])
    tr = Trace.open(p)
    assert tr.version == F.VERSION == 3
    s0, s1 = tr.setup(0), tr.setup(1)
    assert s0["map"] == "park" and s0["side"] == 0 and s0["game_mode_name"] == "Assault"
    assert s0["rules"] == RULES_ASSAULT and s0["towers"] == ["DartMonkey", "TackTower", "BananaFarm"]
    assert s0["powers"] == ["TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes"]
    assert s1["map"] == "swan_lake" and s1["side"] == 1 and s1["towers"] == ["NinjaMonkey"] and s1["powers"] == []
    assert len(list(tr.frames())) == 2  # setup records do not disturb frame assembly
    assert [s.name for s in F.SCHEMAS.values()].count("setup") == 1 and F.R_SETUP in F.VARIABLE


def test_version1_trace_still_reads(tmp_path):
    p = tmp_path / "v1.btrace"
    _write(p, version=1, frames=[_frame(0, 0), _frame(1, 0)])
    tr = Trace.open(p)
    assert tr.version == 1 and tr.setup(0) is None and tr.setups == {}
    assert [f.slot for f in tr.frames()] == [0, 1]
    bad = tmp_path / "v9.btrace"
    _write(bad, version=9)
    with pytest.raises(ValueError):
        Trace.open(bad)


def test_name_tables_are_complete_before_iterating(tmp_path):
    p = tmp_path / "names.btrace"
    _write(p, frames=[_frame(0, t) for t in range(30)], late_names=["BananaFarm", "DartMonkey", "TackTower"])
    tr = Trace.open(p)
    nm = Names.of_trace(tr)  # before any record was read
    assert nm.towers == ["BananaFarm", "DartMonkey", "TackTower"] and nm.tower(4) == "TackTower"
    assert nm.powers == ["TowerPower_Boost"] and tr.match["rect1_a"] == 256.0
    for _ in tr.frames():  # streaming must not shrink the tables back to the early, shorter list
        assert tr.typenames[F.CAT_TOWERS] == ["BananaFarm", "DartMonkey", "TackTower"]
    tr2 = Trace.open(p)
    list(tr2.records())  # streaming first, then lookup
    assert tr2.typenames[F.CAT_TOWERS][-1] == "TackTower"


def test_resolve_map_name():
    names = ["park", "swan_lake", "yellow_brick"]
    assert resolve_map_name("park", names) == "park"
    assert resolve_map_name("Swan_Lake", names) == "swan_lake"
    assert resolve_map_name("yellow brick", names) == "yellow_brick"
    assert resolve_map_name("Assets/JSON/LevelDefinitions/park", names) == "park"
    assert resolve_map_name("atlantis", names) is None


def test_rect_xform_maps_screen_to_field():
    xf = rect_xform(RECT)
    assert xf(1, 300.0, 10.0) == (44.0, 10.0) and xf(0, 16.0, 320.0) == (0.0, 320.0)
    assert rect_usable(RECT) and not rect_usable({k: 0.0 for k in RECT}) and not rect_usable(None)


# ---- need the decrypted game data ----------------------------------------------------------------------------------
def test_resolve_mode_ruleset(gd):
    assert resolve_mode_ruleset("Assault", RULES_ASSAULT, gd.root)[:2] == ("Assault", "FreePowerups_BoostsOnly")
    mode, rs, notes = resolve_mode_ruleset("Assault", ["Default", "Medium", "Assault", "ClassicRules"], gd.root)
    assert (mode, rs) == ("Assault", "ClassicRules") and any("ClassicRules_Defense" in n for n in notes)
    assert resolve_mode_ruleset("Sandbox", ["Default", "Medium", "Sandbox", "Defense", "Sandbox"],
                                gd.root)[:2] == ("Sandbox", "Sandbox")
    mode, rs, notes = resolve_mode_ruleset("Assault", ["Default", "Hard", "Assault", "Nope"], gd.root)
    assert mode == "Assault" and rs is None and any("Hard" in n for n in notes) and any("Nope" in n for n in notes)


def test_trace_setup_uses_recorded_values(gd, tmp_path):
    p = tmp_path / "rec.btrace"
    _write(p, setups=[_setup(0, 1), _setup(1, 0, towers=["NinjaMonkey", "Nope"])], frames=[_frame(0, 0)])
    st = trace_setup(Trace.open(p), gd)
    assert st.map_name == "park" and st.map_sides == ("right", "left") and st.fit is None
    assert (st.mode, st.ruleset) == ("Assault", "FreePowerups_BoostsOnly")
    assert st.towers == (["DartMonkey", "TackTower", "BananaFarm"], ["NinjaMonkey"])
    assert st.source == {"map": "recorded", "mode": "recorded", "loadouts": "recorded"}
    assert any("Nope" in n for n in st.notes)


def _bloons_on(gd, map_name: str, side: str, node: int, off: tuple[float, float], n: int = 120) -> list[list]:
    """Frames of slot 1 with one bloon walking route ``node`` of a map side, at screen offset ``off``."""
    r = gd.map(map_name).sides[side].route_from(node)
    frames = []
    for k in range(n):
        d = r.length * (k + 0.5) / n
        j = max(i for i in range(len(r.cum) - 1) if r.cum[i] <= d)
        seg = r.cum[j + 1] - r.cum[j]
        t = 0.0 if seg <= 0 else (d - r.cum[j]) / seg
        (x0, y0), (x1, y1) = r.points[j], r.points[j + 1]
        b = {"id": 1, "type": 1, "x": x0 + (x1 - x0) * t + off[0], "y": y0 + (y1 - y0) * t + off[1], "distance": d,
             "health": 1.0, "max_health": 1.0, "flags": bytes(8), "removed": 0, "path_index": 0}
        frames.append(_frame(1, k, bloons=[b]))
    return frames


def test_infer_map_from_bloon_positions(gd, tmp_path):
    p = tmp_path / "fit.btrace"
    _write(p, version=1, frames=_bloons_on(gd, "swan_lake", "right", 1, (256.0, 0.0)),
           towers0=["BananaFarm", "DartMonkey"])
    tr = Trace.open(p)
    fit = infer_map(tr, gd)
    assert fit.best.map_name == "swan_lake" and fit.best.sides == {1: "right"}
    assert fit.best.inliers > 0.95 and fit.confidence == "high"
    assert fit.best.offsets[1] == pytest.approx((256.0, 0.0), abs=1e-3)
    st = trace_setup(tr, gd)
    assert st.map_name == "swan_lake" and st.map_sides == ("left", "right") and st.mode is None
    assert st.source["map"].startswith("inferred (high")


def test_infer_map_without_bloons(gd, tmp_path):
    p = tmp_path / "empty.btrace"
    _write(p, version=1, frames=[_frame(0, 0)])
    fit = infer_map(Trace.open(p), gd)
    assert fit.best is None and fit.confidence == "none"


def test_diff_cli_needs_no_flags_for_a_v2_trace(gd, tmp_path):
    p = tmp_path / "cli.btrace"
    _write(p, setups=[_setup(0, 0), _setup(1, 1)], frames=[_frame(0, t) for t in range(3)] +
           [_frame(1, t) for t in range(3)])
    out = io.StringIO()
    with redirect_stdout(out):
        diff_main([str(p), "--info"])
    assert "setup: map park sides left,right [recorded]" in out.getvalue()
    out = io.StringIO()
    with redirect_stdout(out):
        rc = diff_main([str(p), "--tick-offset", "0", "--max-ticks", "2"])
    text = out.getvalue()
    assert rc in (0, 1), text
    assert "using map park sides left,right, mode Assault, ruleset FreePowerups_BoostsOnly, coords rect" in text
    assert "DartMonkey" in text and "TackTower" in text
    out = io.StringIO()
    with redirect_stdout(out):
        diff_main([str(p), "--tick-offset", "0", "--max-ticks", "2", "--map", "swan_lake", "--map-sides",
                   "right,left", "--coords", "raw"])
    assert "using map swan_lake sides right,left" in out.getvalue() and "coords raw" in out.getvalue()


@pytest.mark.skipif(not REAL_TRACE.exists(), reason="real trace not present")
def test_real_v1_trace_fits_dungeon(gd):
    tr = Trace.open(REAL_TRACE)
    assert tr.version == 1 and len(Names.of_trace(tr).towers) == 52  # names before iterating
    fit = infer_map(tr, gd)
    assert fit.best.map_name == "dungeon" and fit.best.sides == {1: "right"} and fit.confidence == "high"
    assert fit.best.offsets[1] == pytest.approx((256.0, 0.0), abs=0.01)
    st = trace_setup(tr, gd)
    assert st.towers[1] == ["MonkeyApprentice", "GlueGunner"]
