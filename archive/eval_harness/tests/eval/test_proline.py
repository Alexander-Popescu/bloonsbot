"""The harness's ``proline`` opponent (the reacting pro, ``docs/decision/PRO_OPPONENT_REACTING_2026-10-31.md`` section
4): the spec parser, the ``line=`` player param of a ``search`` spec, the draw (``harness.pro_game``, as for ``pro``),
the player the spec resolves to ([W10] the root player on the record's loadout; ``line=`` names the record), and one
short in-process game on a planted dataset (records, summary, no refused action)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from bloonsim.decision import prolines as PL
from bloonsim.eval.harness import EvalConfig, build_jobs, evaluate, parse_spec, split_line, to_markdown, variant_spec

TOWERS = ["BananaFarm", "BoomerangThrower", "NinjaMonkey"]
POWERS = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")


@pytest.fixture(scope="module")
def cgd():
    from bloonsim import fast
    from bloonsim.data.gamedata import load_game_data

    why = fast.extension_problem()
    if why is not None:
        pytest.skip(f"C++ extension unavailable: {why.label}")
    return load_game_data()


def _rec(mid: str) -> dict:
    """Both slots: a farm r1 (legal on both park sides), its upgrade r2, a two-wave RedGroup1 rush r2 (recorded
    cost 300 each: a rush event of the record)."""
    acts, sends = [], []
    for p in (0, 1):
        acts += [{"tick": 600, "p": p, "r": 1, "dt": 100, "type": "PlaceTower", "tower": 0, "tower_type": "BananaFarm",
                  "x": 50.0, "y": 30.0, "cash_before": 1200.0, "income_before": 250.0},
                 {"tick": 1400, "p": p, "r": 2, "dt": 50, "type": "UpgradeTower", "tower": 0,
                  "tower_type": "BananaFarm", "path": 0, "tier": 1, "cash_before": 600.0, "income_before": 250.0}]
        sends += [{"tick": t, "p": p, "r": 2, "dt": t - 1500 + 60, "bloonset": "RedGroup1", "bloon": "Red",
                   "count": 1, "camo": False, "regen": False, "cost": 300.0, "eco": 0.0, "arrive": t + 1,
                   "head": t + 60, "end": t + 150, "cash_before": 900.0, "income_before": 250.0}
                  for t in (1560, 1600)]
    sends.sort(key=lambda s: (s["tick"], s["p"]))
    return {"match_id": mid, "map": "park", "kind": "battles_tv_replay", "mode": "Arena", "ruleset": "Default",
            "room": {"name": "ZOMG Arena", "icon": None}, "sides": ["left", "right"], "sends_attributed": True,
            "tick_offset": 0, "lottery_tower": False, "ticks": [0, 6000], "result": {"winner": 1, "final_round": 3},
            "round_state": {"0": {"1": {}, "2": {}, "3": {}}, "1": {"1": {}, "2": {}, "3": {}}},
            "lives": {"0": [[0, 150]], "1": [[0, 150]]},
            "players": [{"slot": 0, "side": "left", "towers": TOWERS, "name": f"{mid}-left", "rank": None,
                         "lottery": None},
                        {"slot": 1, "side": "right", "towers": TOWERS, "name": f"{mid}-right", "rank": 7,
                         "lottery": None, "powers_sim": list(POWERS)}],
            "actions": acts, "sends": sends}


@pytest.fixture
def dataset(tmp_path: Path, monkeypatch) -> Path:
    ds = tmp_path / "ds"
    (ds / "inputs").mkdir(parents=True)
    with open(ds / "matches.jsonl", "w", encoding="utf-8") as fh:
        for mid in ("PLA", "PLB"):
            fh.write(json.dumps(_rec(mid)) + "\n")
            (ds / "inputs" / f"{mid}.json").write_text("[]")
    monkeypatch.setattr(PL, "PRO_FULL_DIR", tmp_path / "pro_full")  # never decision/plans
    return ds


# ---------------------------------------------------------------------------------------------------- specs

def test_parse_proline_spec() -> None:
    assert parse_spec("proline") == [("proline", {"kind": "proline", "match_id": None, "slot": None})]
    (label, p), = parse_spec("proline:DUAATBU/1,powers=0")
    assert label == "proline:DUAATBU/1,powers=0"
    assert p == {"kind": "proline", "match_id": "DUAATBU", "slot": 1, "powers": 0}
    assert parse_spec("proline,preset=default")[0][1] == {"kind": "proline", "match_id": None, "slot": None,
                                                          "preset": "default"}
    for bad in ("proline:DUAATBU", "proline:DUAATBU/2", "proline,max_defer_s=5", "prolinex"):
        with pytest.raises(ValueError):
            parse_spec(bad)
    assert parse_spec("pro")[0][1]["kind"] == "pro"  # the pro grammar is unchanged


def test_search_spec_line_param() -> None:
    (label, p), = parse_spec("search:defence_only,line=pro_full:DUAATBU/1")
    assert label == "search:defence_only,line=pro_full:DUAATBU/1"
    assert p == {"kind": "search", "preset": "defence_only", "line": "pro_full:DUAATBU/1"}
    assert parse_spec("search:line=/tmp/x.json")[0][1] == {"kind": "search", "preset": "default",
                                                           "line": "/tmp/x.json"}
    assert parse_spec("search:defence_only")[0][1] == {"kind": "search", "preset": "defence_only"}  # unchanged
    assert split_line("search:a,line=pro_full:X/0,b=1@default") == ("search:a,b=1@default", "pro_full:X/0")
    assert split_line("meta") == ("meta", None) and split_line("search:a") == ("search:a", None)
    with pytest.raises(ValueError):
        split_line("search:a,line=")
    assert variant_spec("search:default,line=pro_full:X/0", "attack=0") == "search:default,attack=0,line=pro_full:X/0"


# ---------------------------------------------------------------------------------------------------- the draw

def _opp(job, meta) -> tuple[dict, int]:
    slot = 1 - meta.bot_side
    return dict(job.players[slot].params), slot


@pytest.mark.needs_game_data
def test_the_draw_is_the_pro_draw_and_the_opponent_a_line_player(cgd, dataset: Path) -> None:
    cfg = EvalConfig(bot="meta", opponent="proline", maps=("park",), seed=3, dataset=str(dataset))
    jobs, metas = build_jobs(cfg, cgd, 0, 8)
    pjobs, pmetas = build_jobs(dataclasses.replace(cfg, opponent="pro"), cgd, 0, 8)
    ejobs, emetas = build_jobs(dataclasses.replace(cfg, opponent="easy"), cgd, 0, 8)
    for job, m, pj, pm, em in zip(jobs, metas, pjobs, pmetas, emetas):
        o, slot = _opp(job, m)
        po, _ = _opp(pj, pm)
        # the same record and slot, map sides, loadouts (towers and recorded powers), rules as the ``pro`` game
        assert m.pro[:5] == (po["match_id"], po["slot"], po["name"], po["rank"], po["side"])
        assert job.config.map_sides == pj.config.map_sides and job.config.loadouts == pj.config.loadouts
        assert (job.config.mode, job.config.ruleset, m.pro_rules) == (pj.config.mode, pj.config.ruleset,
                                                                      pm.pro_rules)
        assert (m.seed, m.bot_side, m.jitter[m.bot_side]) == (pm.seed, pm.bot_side, pm.jitter[pm.bot_side])
        # the opponent is the decision player on the slot's full line; it keeps the harness's jitter draws
        assert o["kind"] == "search" and o["line"] == f"pro_full:{po['match_id']}/{po['slot']}" == m.pro[5]
        assert o["preset"].split(",")[0] == "defence_only"
        assert m.jitter[slot] == em.jitter[slot] and m.opponent == "proline"
        assert (PL.PRO_FULL_DIR / f"{po['match_id']}_{po['slot']}.json").is_file()  # built in this process
    assert {m.pro[0] for m in metas} == {"PLA", "PLB"}
    fixed, fmetas = build_jobs(dataclasses.replace(cfg, opponent="proline:PLA/1,powers=0"), cgd, 0, 2)
    for job, m in zip(fixed, fmetas):
        assert m.pro[:2] == ("PLA", 1) and job.config.map_sides[1 - m.bot_side] == "right"
        assert job.config.loadouts[1 - m.bot_side].powers == ()


# ---------------------------------------------------------------------------------------------------- one game

@pytest.mark.needs_game_data
def test_one_short_harness_game_against_the_proline(cgd, dataset: Path) -> None:
    cfg = EvalConfig(bot="meta", opponent="proline", maps=("park",), seed=3, rounds=3, max_games=2, batch=2,
                     workers=0, sprt_stop=False, dataset=str(dataset))
    s = evaluate(cfg, cgd)
    assert s["games"] == 2
    for r in s["records"]:
        assert r["pro_match_id"] in ("PLA", "PLB") and r["pro_slot"] in (0, 1) and "pro_stats" not in r
        assert r["pro_line"] == f"pro_full:{r['pro_match_id']}/{r['pro_slot']}"
        assert r["pro_name"] == f"{r['pro_match_id']}-{r['pro_side']}"
        assert (r["mode"], r["ruleset"], r["pro_mode"], r["pro_ruleset"]) == ("Arena", "Default", "Arena", "Default")
        # no refused action ([W10] the root seat holds a scheduled row the match would refuse: cash, a full queue)
        assert r["rejected"] == 0
        assert r["end_round"] >= 3
    assert s["pro"]["games"] == 2 and s["pro"]["lines"] == 2 and s["pro"]["totals"]["actions"] == 0
    assert "Pro opponent (proline: " in to_markdown(s)
    # [W10] the seat is the root player (kind=search) on the record's loadout: the line player that replayed the
    # slot's scheduled rushes was deleted, so the seat's own actions are not pinned here
