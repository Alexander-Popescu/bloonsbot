"""The reacting pro opponent's eco as a schedule (branch ``proline-eco``; ROADMAP forward order item 4;
``docs/decision/PRO_OPPONENT_REACTING_2026-10-31.md`` "Status 2026-11-01 (eco schedule)"): ``prolines.full_line``
replays the record's own eco sends at the pro's tick (``full_eco_schedule``), cash permitting and skipped after
``ECO_SEND_MAX_WAIT_S``, with the eco windows off (no quota); the attack rushes are unchanged. The decision player
fires a scheduled eco send above its holds except while sends are on our field or a kill order is out
(``SearchPlayer._fire_rush``). A hand-made record; planted boards as in ``test_spend.py``."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from bloonsim.decision import prolines as PL
from bloonsim.decision.lines import load_line
from bloonsim.decision.player import LINE_ECO_PREFIX

META = ["Bloonchipper", "BananaFarm", "MonkeyApprentice"]


def _send(tick, p, r, bloonset, cost, eco, *, dt=999, camo=False, income=300.0):
    """A sends row; ``dt`` deliberately wrong by default (the schedule reads the round's start in ``rounds``)."""
    return {"tick": tick, "p": p, "r": r, "dt": dt, "bloonset": bloonset, "bloon": bloonset.rstrip("0123456789"),
            "count": 1, "camo": camo, "regen": False, "cost": cost, "eco": eco, "arrive": tick + 1,
            "head": tick + 60, "end": tick + 150, "cash_before": 1000.0, "income_before": income}


def _record(sends, *, rounds=range(1, 7), start=lambda r: 600 * r, final_round=8):
    """Two slots on park with the META loadout; slot 0 (left) is the pro under test, each slot one farm r1. Slot 0's
    round ``r`` starts at ``start(r)`` (slot 1's 20 ticks later) for the rounds in ``rounds``."""
    acts = [{"tick": 700, "p": p, "r": 1, "dt": 100, "type": "PlaceTower", "tower": 0, "tower_type": "BananaFarm",
             "x": 60.0 if p == 0 else 500.0, "y": 40.0, "cash_before": 650.0, "income_before": 300.0}
            for p in (0, 1)]
    sends = sorted(sends, key=lambda s: (s["tick"], s["p"]))
    return {"match_id": "ECO1", "map": "park", "kind": "battles_tv_replay", "mode": "Arena", "ruleset": "Default",
            "room": {"name": "ZOMG Arena", "icon": None}, "sides": ["left", "right"], "sends_attributed": True,
            "tick_offset": 0, "lottery_tower": False, "ticks": [0, 9000],
            "result": {"winner": 0, "final_round": final_round},
            "round_state": {str(p): {str(r): {} for r in range(1, final_round + 1)} for p in (0, 1)},
            "rounds": [{"round": r, "start": [start(r), start(r) + 20]} for r in rounds],
            "lives": {"0": [[0, 150]], "1": [[0, 150]]},
            "players": [{"slot": 0, "side": "left", "towers": META, "name": "PRO", "rank": 2, "lottery": None},
                        {"slot": 1, "side": "right", "towers": META, "name": "OPP", "rank": None, "lottery": None}],
            "actions": acts, "sends": sends}


def eco_record():
    """Slot 0: in round 2 (start 1200) a run of three GroupedRed1 3 ticks apart (1300-1306), one more 14 ticks later
    (1320: a new entry), a GroupedBlue1 3 ticks after it (another bloonset: a new entry), together an eco-only rush
    cluster; in round 5 (start 3000) an attack rush CeramicGroup1 3100 / eco GroupedRed1 3130 / CeramicGroup1 3160;
    in round 7 (no start in ``rounds``) a GroupedRed1 at 4300 with ``dt`` 120. Slot 1: one eco send r3 (not ours)."""
    sends = [_send(1300, 0, 2, "GroupedRed1", 150.0, 10.0), _send(1303, 0, 2, "GroupedRed1", 150.0, 10.0),
             _send(1306, 0, 2, "GroupedRed1", 150.0, 10.0), _send(1320, 0, 2, "GroupedRed1", 150.0, 10.0),
             _send(1323, 0, 2, "GroupedBlue1", 150.0, 10.0),
             _send(3100, 0, 5, "CeramicGroup1", 500.0, 0.0, dt=100), _send(3130, 0, 5, "GroupedRed1", 150.0, 10.0),
             _send(3160, 0, 5, "CeramicGroup1", 500.0, 0.0),
             _send(4300, 0, 7, "GroupedRed1", 150.0, 10.0, dt=120),
             _send(1900, 1, 3, "GroupedRed1", 150.0, 10.0)]
    return _record(sends)


def price(kind, tower, path, tier):
    return {"place": 400.0, "upgrade": 300.0}.get(kind)


def _eco(rushes):
    return [r for r in rushes if r.name.startswith(LINE_ECO_PREFIX)]


# ---------------------------------------------------------------------------------------------------- the line

def test_eco_sends_become_a_schedule_at_the_pros_ticks():
    line = PL.full_line(eco_record(), 0, price=price)
    eco = _eco(line.base.rushes)
    got = [(r.name, r.round, r.delay_s, [(s.bloonset, s.camo, s.regrow, s.count) for s in r.sends], r.min_cash,
            r.max_wait_s, r.window_s) for r in eco]
    w = PL.ECO_SEND_MAX_WAIT_S
    assert got == [
        # a run of three identical sends within one decision period (6 ticks): one entry, count 3, delay from the
        # round's start in ``rounds`` (1300 - 1200), window = its span + the wait
        ("pro_eco@1300", 2, round(100 / 60, 2), [("GroupedRed1", False, False, 3)], 0.0, w, round(6 / 60 + w, 2)),
        ("pro_eco@1320", 2, 2.0, [("GroupedRed1", False, False, 1)], 0.0, w, w),
        ("pro_eco@1323", 2, round(123 / 60, 2), [("GroupedBlue1", False, False, 1)], 0.0, w, w),
        ("pro_eco@3130", 5, round(130 / 60, 2), [("GroupedRed1", False, False, 1)], 0.0, w, w),
        ("pro_eco@4300", 7, 2.0, [("GroupedRed1", False, False, 1)], 0.0, w, w)]  # round 7: the row's dt
    assert PL.full_eco_schedule(eco_record(), 0, run_ticks=6) == tuple(eco)
    # slot 1's eco send is not slot 0's
    assert [r.name for r in PL.full_eco_schedule(eco_record(), 1)] == ["pro_eco@1900"]


def test_the_attack_rush_is_still_a_rush_and_the_order_is_by_tick():
    line = PL.full_line(eco_record(), 0, price=price)
    attack = [r for r in line.base.rushes if not r.name.startswith(LINE_ECO_PREFIX)]
    (a,) = attack  # the round-2 cluster is eco only: no attack rush
    assert a.name == "pro@3100" and a.round == 5 and a.delay_s == round(100 / 60, 2)
    assert [(s.bloonset, s.count) for s in a.sends] == [("CeramicGroup1", 2)]  # its eco wave is in the schedule
    assert a.max_wait_s == PL.RUSH_MAX_WAIT_S and a.window_s == round(60 / 60 + PL.RUSH_WINDOW_SLACK_S, 2)
    # attack rushes and eco sends in one (round, delay) order; the scripted machinery keeps it
    names = [r.name for r in line.base.rushes]
    assert names == ["pro_eco@1300", "pro_eco@1320", "pro_eco@1323", "pro@3100", "pro_eco@3130", "pro_eco@4300"]
    assert [r.name for r in line.to_config().all_rushes()] == names


def test_the_eco_windows_are_off_and_the_meta_counts_the_schedule():
    line = PL.full_line(eco_record(), 0, price=price)
    assert [(w.from_round, w.policy.enabled, w.policy.sends_per_round) for w in line.eco] == [(0, False, None)]
    pro = line.meta["pro"]
    assert pro["rush_events"] == {"own": 2, "eco_only": 1, "rushes": 1, "rounds": [5], "opponent": 0,
                                  "opponent_eco_only": 0, "eco_sends": 7, "eco_entries": 5}
    assert pro["params"]["eco_schedule"] is True and pro["params"]["eco_send_max_wait_s"] == PL.ECO_SEND_MAX_WAIT_S
    assert [(s.kind, s.tower) for s in line.build] == [("place", "BananaFarm")]  # the steps are unchanged


def test_eco_schedule_off_is_the_line_before_the_branch():
    line = PL.full_line(eco_record(), 0, price=price, eco_schedule=False)
    from bloonsim.trace import dataset_tables as DT

    row = DT.sequences([eco_record()], {"ECO1": (0,)})[0]
    assert line.eco == PL.eco_windows([PL.seq_row(row)], PL.bot_line().eco[0].policy)  # [B1] never meta's
    assert [r.name for r in line.base.rushes] == ["pro@3100"] and not _eco(line.base.rushes)
    pro = line.meta["pro"]
    assert pro["params"]["eco_schedule"] is False and "eco_send_max_wait_s" not in pro["params"]
    assert "eco_sends" not in pro["rush_events"] and pro["rush_events"]["rushes"] == 1


def test_literal_rush_rule_with_the_schedule_sends_no_eco_wave_twice():
    """``eco_rushes=True``: the eco-only cluster counts as a rush event (the opponent windows' rule), but its waves
    are eco sends, already scheduled: it makes no rush, and the attack rush carries no eco wave."""
    line = PL.full_line(eco_record(), 0, price=price, eco_rushes=True)
    assert [r.name for r in line.base.rushes if not r.name.startswith(LINE_ECO_PREFIX)] == ["pro@3100"]
    assert sum(s.count for r in _eco(line.base.rushes) for s in r.sends) == 7


def test_the_line_round_trips_and_a_stale_stored_line_is_rebuilt(tmp_path, monkeypatch):
    line = PL.full_line(eco_record(), 0, price=price)
    p = PL._save_atomic(line, tmp_path / "x.json")
    assert load_line(p) == line and load_line(p).base.rushes == line.base.rushes
    # ensure_full: a stored line built before the schedule (no params.eco_schedule) is rebuilt; a current one is kept
    ds = tmp_path / "ds"
    ds.mkdir()
    (ds / "matches.jsonl").write_text(json.dumps(eco_record()) + "\n", encoding="utf-8")
    monkeypatch.setattr(PL, "record_price", lambda rec: price)
    out = tmp_path / "pro_full"
    stale = PL.full_line(eco_record(), 0, price=price, eco_schedule=False)
    d = json.loads(json.dumps(PL.line_to_dict(stale)))
    del d["meta"]["pro"]["params"]["eco_schedule"]
    target = PL.full_line_path("ECO1", 0, out)
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(d), encoding="utf-8")
    assert PL.ensure_full("ECO1", 0, dataset=ds, out_dir=out) == target
    got = load_line(target)
    assert got.meta["pro"]["params"]["eco_schedule"] is True and len(_eco(got.base.rushes)) == 5
    stamp = target.stat().st_mtime_ns
    PL.ensure_full("ECO1", 0, dataset=ds, out_dir=out)
    assert target.stat().st_mtime_ns == stamp  # current: not rebuilt


# ---------------------------------------------------------------------------------------------------- the player
# round 18 planted on park (test_spend.py's board), the line installed with its rushes as the proline opponent's
# (``eval.players``: ``planner.install_line(..., rushes=True)``); the record's round 18 starts at tick 6000

ROUND = 18
ECO = "GreenGroup1"
DELAY = 60  # ticks into the round


def _player_line(*, attack=False):
    sends = [_send(6000 + DELAY, 0, ROUND, ECO, 100.0, 6.0)]
    if attack:  # an attack rush of the same round at the same tick (two waves: cost 800 >= income)
        sends = [_send(6000 + DELAY, 0, ROUND, "CeramicGroup1", 400.0, 0.0, dt=DELAY),
                 _send(6000 + DELAY + 10, 0, ROUND, "CeramicGroup1", 400.0, 0.0)]
    rec = _record(sends, rounds=range(1, ROUND + 2), start=lambda r: 6000 + (r - ROUND) * 600, final_round=ROUND + 1)
    return PL.full_line(rec, 0, price=price)


def _setup(gd, cash, line):
    from bloonsim.decision.config import preset
    from bloonsim.decision.planner import install_line
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(tuple(META)), Loadout(tuple(META))), seed=1)
    sc = Scenario(config=cfg, round=ROUND, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=300.0, lives=150),
                           PlayerSpec(cash=500.0, income=300.0, lives=150)), natural_waves="none")
    ms = build_state(sc, gd)
    p = SearchPlayer(preset("defence_only"), gd=gd)
    install_line(p, line, source="test", rushes=True)
    p.reset(match_info(ms, gd, 0))
    p.model = None
    obs = build_observation(ms, gd, 0, ms.config.visibility[0], ms.tick)
    assert p.line_rushes and [r.name for r in p._rushes] == [r.name for r in line.base.rushes]
    return p, obs


def _at(p, obs, dt, cash=None):
    """The observation ``dt`` ticks later (cash ``cash`` when given), ingested as ``act`` would."""
    o = replace(obs, tick=obs.tick + dt)
    if cash is not None:
        o = replace(o, me=replace(o.me, cash=float(cash)))
    p._ingest(o)
    return o


def _eco_sends(out):
    return [q for q in out if q.kind == "send" and q.action.bloonset == ECO]


@pytest.mark.needs_game_data
def test_a_scheduled_eco_send_goes_out_at_its_tick_when_cash_allows(gd):
    p, obs = _setup(gd, 2000.0, _player_line())
    (r,) = p._rushes
    assert r.name == f"{LINE_ECO_PREFIX}{6000 + DELAY}" and r.delay_s == 1.0
    o = _at(p, obs, 0)  # the round's start as the player sees it
    assert not _eco_sends(p._spend(o, [], []))
    o = _at(p, obs, DELAY - 1)
    assert not _eco_sends(p._spend(o, [], []))  # not before the pro's tick
    o = _at(p, obs, DELAY)
    out = p._spend(o, [], [])
    (q,) = _eco_sends(out)
    assert q.cost > 0 and p._rush_state[0].phase == "done" and p.line_rush_sends == 1
    assert p.report()["line_rushes"]["eco"] == {"entries": 1, "scheduled": 1, "sent": 1, "missed": 0, "skipped": 0}
    assert not any("line eco" in s for s in p.orders)  # a send that went out is no order


@pytest.mark.needs_game_data
def test_a_scheduled_eco_send_is_skipped_after_its_wait_when_cash_does_not_allow(gd):
    p, obs = _setup(gd, 0.0, _player_line())
    (r,) = p._rushes
    wait = int(round(r.window_s * 60))
    _at(p, obs, 0)
    for dt in (DELAY, DELAY + wait // 2, DELAY + wait - 1):
        o = _at(p, obs, dt)
        assert not _eco_sends(p._spend(o, [], []))
        assert p._rush_state[0].phase == "firing"  # waiting for cash inside its window
    o = _at(p, obs, DELAY + wait, cash=0.0)
    assert not _eco_sends(p._spend(o, [], []))
    assert p._rush_state[0].phase == "done" and p._rush_state[0].remaining == [1]  # skipped, never queued
    assert any("line eco" in s and "skipped" in s for s in p.orders)
    o = _at(p, obs, DELAY + wait + 6, cash=5000.0)  # cash afterwards: the skipped send stays skipped
    assert not _eco_sends(p._spend(o, [], [])) and p.line_rush_sends == 0


@pytest.mark.needs_game_data
def test_a_scheduled_eco_send_goes_out_above_a_fix_hold(gd):
    """A fix need in its hold state (the periodic threat think's: not a rush on our field) holds rung 6 eco; the
    scheduled eco send goes out above it."""
    import importlib.util
    import pathlib

    spec = importlib.util.spec_from_file_location("_test_spend_helpers_proline_eco",
                                                  pathlib.Path(__file__).with_name("test_spend.py"))
    H = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(H)
    p, obs = _setup(gd, 0.0, _player_line())
    price_ = p.knowledge.place_cost("Bloonchipper")
    p, obs = _setup(gd, price_, _player_line())
    _at(p, obs, 0)
    H._bfb_threat(gd, p, obs, buy_in=212)
    assert p._need is not None and p._need.source != "event" and not p._field_danger(obs)
    o = _at(p, obs, DELAY)
    out = p._spend(o, [], [])
    assert p.last_arbitration.fix == "hold" and len(_eco_sends(out)) == 1


@pytest.mark.needs_game_data
def test_a_scheduled_eco_send_stands_down_on_our_field_and_for_a_kill_order(gd):
    from bloonsim.players.scripted import _Budget

    # sends on our field (a rush event's danger pause): nothing this decision, the wait goes on; once the field is
    # clear inside the window it goes out
    p, obs = _setup(gd, 2000.0, _player_line())
    _at(p, obs, 0)
    o = _at(p, obs, DELAY)
    p._danger_field_until = int(o.tick) + 30
    assert p._field_danger(o)
    assert not _eco_sends(p._spend(o, [], [])) and p.spend_stats["line_eco_off_field"] == 1
    assert p._rush_state[0].phase == "firing"
    o = _at(p, obs, DELAY + 36)
    assert len(_eco_sends(p._spend(o, [], []))) == 1 and p.spend_stats["line_eco_off_field"] == 1
    # a kill order out (our own rush): the scheduled eco send stands down (the line's rushes alone, as _spend runs them)
    p, obs = _setup(gd, 2000.0, _player_line())
    _at(p, obs, 0)
    o = _at(p, obs, DELAY)
    p._kill = object()
    out: list = []
    p._line_rush(o, _Budget(2000.0), out, [])
    assert not _eco_sends(out) and p.spend_stats["line_eco_off_order"] == 1
    p._kill = None
    p._line_rush(_at(p, obs, DELAY + 6), _Budget(2000.0), out, [])
    assert len(_eco_sends(out)) == 1


@pytest.mark.needs_game_data
def test_an_attack_rush_keeps_todays_rule_on_our_field(gd):
    from bloonsim.players.scripted import _Budget

    line = _player_line(attack=True)
    assert not _eco(line.base.rushes) and len(line.base.rushes) == 1
    p, obs = _setup(gd, 5000.0, line)
    _at(p, obs, 0)
    o = _at(p, obs, DELAY)
    p._danger_field_until = int(o.tick) + 300
    out: list = []
    p._line_rush(o, _Budget(5000.0), out, [])
    assert [q.action.bloonset for q in out if q.kind == "send"] == ["CeramicGroup1"]  # sends_per_decision 1
    assert "line_eco_off_field" not in p.spend_stats
