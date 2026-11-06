"""Pro lines from purchase sequences (decision/prolines.py, brief B3 of PRO_DATA_TO_DEFAULTS_2026-10-25 section 3).

Synthetic ``sequences`` rows in the column shape of ``trace.dataset_tables.SEQUENCE_COLUMNS`` (never traces)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from bloonsim.decision import prolines as PL
from bloonsim.decision.lines import ensure_steps_match, load_line
from bloonsim.players.scripted import EcoPolicy

LOADOUT = ["NinjaMonkey", "BananaFarm", "BoomerangThrower"]
KEY = "BananaFarm+BoomerangThrower+NinjaMonkey"


def _step(i, kind, r, cash, tower, tower_type=None, path=None, tier=None, mode=None, key=None):
    s = {"i": i, "kind": kind, "tick": 100 * i, "r": r, "dt": 10, "cash_before": cash, "income_before": 300.0,
         "tower": tower, "tower_type": tower_type, "path": path, "tier": tier, "upgrade": None, "mode": mode,
         "sacrificed": None}
    s["key"] = key or {"place": f"T:{tower_type}", "upgrade": f"U:{tower}.{path}",
                       "target": f"M:{tower}.{mode}"}[kind]
    return s


def _eco(r, cash, cost=100.0, income=300.0):
    return {"tick": 0, "r": r, "dt": 0, "bloonset": "GroupRed", "cost": cost, "eco": 5.0, "cash_before": cash,
            "income_before": income}


def _row(match_id, slot, weight, result, steps, eco, last_round=12, map_name="park", loadout=LOADOUT):
    """[pro-openings] ``last_round`` 12 by default: the build gate drops rows of games shorter than 10 rounds."""
    by_round = {}
    for s in eco:
        c = by_round.setdefault(str(s["r"]), {"sends": 0, "cost": 0.0, "eco_sends": 0, "eco_cost": 0.0, "eco": 0.0})
        c["sends"] += 1
        c["eco_sends"] += 1
    return {"match_id": match_id, "map": map_name, "side": "left" if slot == 0 else "right", "slot": slot,
            "name": f"p{match_id}{slot}", "rank": 10 + slot, "loadout": list(loadout),
            "loadout_key": "+".join(sorted(loadout)), "lottery": None, "weight": weight, "result": result,
            "last_round": last_round,
            "purchase_key": [s["key"] for s in steps if s["kind"] in ("place", "upgrade")][:12],
            "steps": steps, "eco_sends": eco, "sends_by_round": by_round}


def player_a():  # the winner: the medoid
    steps = [_step(0, "place", 1, 300.0, 0, "BananaFarm"), _step(1, "place", 1, 600.0, 1, "NinjaMonkey"),
             _step(2, "upgrade", 2, 700.0, 0, path=0, tier=1), _step(3, "upgrade", 2, 500.0, 1, path=1, tier=1),
             _step(4, "upgrade", 3, 900.0, 1, path=1, tier=2), _step(5, "upgrade", 4, 1000.0, 0, path=0, tier=2),
             _step(6, "place", 5, 500.0, 2, "MonkeyFarmer"), _step(7, "target", 4, None, 1, mode="Strong")]
    eco = [_eco(3, 400.0), _eco(3, 400.0), _eco(4, 400.0), _eco(4, 400.0), _eco(6, 1500.0, income=400.0)]
    return _row("m1", 0, 1.0, "win", steps, eco)


def player_b():  # the loser of another match: same first six purchases, one edit later
    steps = [_step(0, "place", 1, 400.0, 0, "BananaFarm"), _step(1, "place", 2, 800.0, 1, "NinjaMonkey"),
             _step(2, "upgrade", 3, 1000.0, 0, path=0, tier=1), _step(3, "upgrade", 2, 650.0, 1, path=1, tier=1),
             _step(4, "upgrade", 5, 1200.0, 1, path=1, tier=2), _step(5, "upgrade", 4, 1100.0, 0, path=0, tier=2),
             _step(6, "upgrade", 6, 2000.0, 1, path=1, tier=3), _step(7, "target", 6, None, 1, mode="Close")]
    eco = [_eco(3, 450.0), _eco(3, 450.0), _eco(4, 450.0), _eco(4, 450.0)]
    return _row("m2", 1, 0.25, "loss", steps, eco)


def player_other():  # another opening: its own cluster
    steps = [_step(0, "place", 1, 800.0, 0, "NinjaMonkey"), _step(1, "upgrade", 1, 500.0, 0, path=0, tier=1),
             _step(2, "place", 2, 400.0, 1, "BananaFarm")]
    return _row("m3", 0, 0.5, None, steps, [])


def price(kind, tower, path, tier):
    if kind == "place":
        return {"BananaFarm": 250.0, "NinjaMonkey": 400.0, "BoomerangThrower": 300.0}.get(tower)
    return 100.0 * tier


def _top(rows, map_name="park"):
    built = PL.build_all(rows, price=price, dataset={"dir": "synthetic"})
    return next((c, ln, cs) for c, ln, cs in built if c.map == map_name)


# ---------------------------------------------------------------------------------------------------- clustering

def test_adapter_reads_the_sequences_columns():
    s = PL.seq_row(player_a())
    assert s.key == KEY and s.weight == 1.0 and s.purchase_key[:2] == ("T:BananaFarm", "T:NinjaMonkey")
    assert len(s.steps) == 8 and s.steps[7].mode == "Strong" and s.eco_sends[4].income_before == 400.0


def test_clusters_per_map_and_loadout_and_pool():
    built = PL.build_all([player_a(), player_b(), player_other(),
                          {**player_other(), "match_id": "m4", "map": "mine"}], price=price)
    keys = sorted((c.map or PL.POOL, len(cs)) for c, _, cs in built)
    assert keys == [("_pool", 2), ("mine", 1), ("park", 2)]
    c, line, cs = next(x for x in built if x[0].map == "park")
    assert [m.match_id for m in c.members] == ["m1", "m2"] and c.weight == 1.25
    assert [m.match_id for m in cs[1].members] == ["m3"]
    assert PL.medoid(c).match_id == "m1"  # equal summed distance: the heavier member
    assert PL.edit_distance(PL.seq_row(player_a()).purchase_key, PL.seq_row(player_b()).purchase_key) == 1


def test_opening_shape_gates_and_describe():
    """[pro-openings] A built line is an opening: the medoid's first six purchases (MonkeyFarmer, outside the
    loadout, dropped; the target step after the sixth purchase left out), never urgent, ``min_round`` the members'
    p25, ``min_cash`` the medoid's capped ``cash_before`` ([pro-opening-cash]; 0 in branch ``pro-openings``), one
    eco window from round 0 holding the base line's default eco (``meta.pro.eco`` = ``default``: the Planner plays
    the player's own eco). Before 2026-11-01 the line carried the members' eco windows (off to r3, a 2.0 quota, a
    0.17 quota from r6)."""
    from bloonsim.decision.lines import OPENING_ECO, is_opening

    c, line, _ = _top([player_a(), player_b(), player_other()])
    assert line.towers == tuple(KEY.split("+")) and line.map_name == "park"
    b = line.build
    assert [(s.kind, s.tower or s.ref, s.path) for s in b] == [
        ("place", "BananaFarm", 0), ("place", "NinjaMonkey", 0), ("upgrade", "t0", 0), ("upgrade", "t1", 1),
        ("upgrade", "t1", 1), ("upgrade", "t0", 0)]
    N = PL.NEVER_ROUND
    assert [(s.min_round, s.by_round, s.min_cash) for s in b] == [
        (1, N, 300.0),         # r [1, 1]; $300 recorded, under 1.5 x $250
        (1, N, 600.0),         # r [1, 2]: p25 1.25 -> 1; $600 = 1.5 x $400
        (2, N, 150.0),         # $700 capped at 1.5 x $100
        (2, N, 150.0),
        (3, N, 300.0),         # r [3, 5]: 3.5 -> 3; $900 capped at 1.5 x $200
        (4, N, 300.0)]
    assert all(s.deadline() == N for s in b)
    assert b[0].book_slot == 0 and b[1].book_slot == 0
    own_eco = PL.bot_line().eco  # [B1] the bot's own base, never a hand-built strategy's
    assert line.eco == own_eco and len(line.eco) == 1 and line.eco[0].from_round == 0
    assert line.base.name == line.name and not line.base.rushes and line.base.description == PL.bot_line().base.description
    assert line.eco[0].policy.sends_per_round is None  # never the members' quota
    pro = line.meta["pro"]
    assert pro["eco"] == OPENING_ECO and is_opening(line)
    assert pro["opening"] == {"purchases": 6, "steps": 6, "medoid_steps": 7}
    assert line.describe().startswith(f"pro_park_{KEY} [park] eco: r0+:") and line.describe().endswith(
        "first steps: place BananaFarm@r1-999 $300 slot0, place NinjaMonkey@r1-999 $600 slot0, upgrade t0.0@r2-999 "
        "$150, upgrade t1.1@r2-999 $150")
    assert not line.base.rushes and not line.base.rush_schedule


def test_opening_min_cash_is_the_medoids_recorded_cash():
    """[pro-opening-cash] ``min_cash`` = the medoid's ``cash_before`` capped at 1.5 x the price (``prolines._capped``,
    as the full recorded lines): 0 where the medoid recorded no cash, a member's cash never used (b's $5000 is not
    the medoid's); ``opening_min_cash=False`` (``build --no-opening-min-cash``) gives 0 on every step, the rule of
    branch ``pro-openings``."""
    a = player_a()
    a["steps"][0]["cash_before"] = None
    b = player_b()
    b["steps"][1]["cash_before"] = 5000.0
    _, line, _ = _top([a, b])
    assert PL.medoid(_top([a, b])[0]).match_id == "m1"
    assert [s.min_cash for s in line.build] == [0.0, 600.0, 150.0, 150.0, 300.0, 300.0]
    assert all(s.by_round == PL.NEVER_ROUND for s in line.build)
    off = next(ln for c, ln, _ in PL.build_all([a, b], price=price, opening_min_cash=False) if c.map == "park")
    assert all(s.min_cash == 0.0 for s in off.build) and len(off.build) == len(line.build)


def test_opening_min_cash_is_capped_at_one_and_a_half_prices():
    """[pro-opening-cash] A medoid step bought with far more cash than its price (the Banana Farm, $250, bought
    holding $5000) waits only for 1.5 x its price ($375), not for the pro's whole bank."""
    a = player_a()
    a["steps"][0]["cash_before"] = 5000.0
    _, line, _ = _top([a, player_b()])
    assert line.build[0].tower == "BananaFarm" and line.build[0].min_cash == 375.0 == PL.MIN_CASH_CAP * 250.0
    assert line.build[0].by_round == PL.NEVER_ROUND


def _long_medoid(match_id="L1", **kw):
    """Eight purchases with a targeting change between the second and third (Ninja -> Strong at r2)."""
    steps = [_step(0, "place", 1, 300.0, 0, "BananaFarm"), _step(1, "place", 1, 600.0, 1, "NinjaMonkey"),
             _step(2, "target", 2, None, 1, mode="Strong"),
             _step(3, "upgrade", 2, 700.0, 0, path=0, tier=1), _step(4, "upgrade", 2, 500.0, 1, path=1, tier=1),
             _step(5, "place", 3, 900.0, 2, "BoomerangThrower"), _step(6, "upgrade", 4, 1000.0, 0, path=0, tier=2),
             _step(7, "upgrade", 5, 1000.0, 2, path=0, tier=1), _step(8, "upgrade", 6, 1500.0, 1, path=1, tier=2)]
    return _row(match_id, 0, 1.0, "win", steps, [_eco(3, 400.0), _eco(4, 400.0)], **kw)


def test_opening_keeps_k_purchases_with_spots_and_modes():
    """[pro-openings] The opening is the built order's prefix ending at the sixth purchase: the target step between
    the purchases kept with its mode, the recorded spot / side on the place steps, the last two upgrades left out;
    ``opening_k`` sets the length (0 = every step) and is recorded in ``meta.pro.params``."""
    row = _with_spots(_long_medoid(), [(30.0, 40.0), (55.5, 60.0), (70.0, 80.0)])
    built = PL.build_all([row], price=price)
    line = next(ln for c, ln, _ in built if c.map == "park")
    assert [(s.kind, s.ref, s.mode) for s in line.build] == [
        ("place", "t0", ""), ("place", "t1", ""), ("target", "t1", "Strong"), ("upgrade", "t0", ""),
        ("upgrade", "t1", ""), ("place", "t2", ""), ("upgrade", "t0", "")]
    assert sum(s.kind in ("place", "upgrade") for s in line.build) == PL.OPENING_K == 6
    assert [(s.position, s.position_side) for s in line.build if s.kind == "place"] == [
        ((30.0, 40.0), "left"), ((55.5, 60.0), "left"), ((70.0, 80.0), "left")]
    # [pro-opening-cash] the recorded cash capped at 1.5 x the price (Boomerang 900 -> 450), 0 on the target step
    assert [s.min_cash for s in line.build] == [300.0, 600.0, 0.0, 150.0, 150.0, 450.0, 300.0] and len(line.eco) == 1
    assert line.meta["pro"]["params"]["opening_k"] == 6 and line.meta["pro"]["opening"]["medoid_steps"] == 9
    short = next(ln for c, ln, _ in PL.build_all([row], price=price, opening_k=2) if c.map == "park")
    assert [s.kind for s in short.build] == ["place", "place"] and short.meta["pro"]["params"]["opening_k"] == 2
    every = next(ln for c, ln, _ in PL.build_all([row], price=price, opening_k=0) if c.map == "park")
    assert len(every.build) == 9 and [s.min_cash for s in every.build][7:] == [150.0, 300.0]


# ---------------------------------------------------------------------------------------------------- the gate

def _boss(row, room="Bloonarius Boss Arena"):
    return {**row, "room": {"name": room, "icon": ""}}


def test_gate_drops_short_games_boss_rooms_and_other_rules():
    """[pro-openings] One long row (r12), one short row (r6 < MIN_ROUNDS 10), one boss-room row (its own room), one
    row whose match is a boss room in the dataset's rooms, one row of another rule group: only the long row and a
    ZOMG row enter; the counts are recorded in every line's ``meta.pro.filter``."""
    long_ = player_a()
    short = {**player_b(), "last_round": 6}
    boss = _boss({**player_a(), "match_id": "m7"})
    lych = {**player_a(), "match_id": "m8"}  # no room of its own: the dataset's
    boosts = {**player_a(), "match_id": "m9", "mode": "Arena", "ruleset": "FreePowerups_BoostsOnly"}
    zomg = _boss({**player_b(), "match_id": "m10"}, room="ZOMG Superdome")
    rows = [long_, short, boss, lych, boosts, zomg]
    rooms = {"m1": "ZOMG Superdome", "m8": "Lych Boss Arena"}
    kept, n = PL.gate_rows([PL.seq_row(r) for r in rows], rooms=rooms)
    assert [(s.match_id, s.slot) for s in kept] == [("m1", 0), ("m10", 1)]
    assert n == {"rows": 6, "other_rules": 1, "boss_room": 2, "short": 1, "kept": 2, "room_unknown": 0}
    # without the dataset's rooms m8 is kept (room unknown); --keep-boss-rooms / min_rounds 0 / no group check
    kept2, n2 = PL.gate_rows([PL.seq_row(r) for r in rows])
    assert ("m8", 0) in [(s.match_id, s.slot) for s in kept2] and n2["room_unknown"] == 2 and n2["boss_room"] == 1
    assert PL.gate_rows([PL.seq_row(r) for r in rows], rooms=rooms, boss_rooms=None)[1]["boss_room"] == 0
    assert PL.gate_rows([PL.seq_row(r) for r in rows], rooms=rooms, min_rounds=0)[1]["short"] == 0
    assert PL.gate_rows([PL.seq_row(r) for r in rows], rooms=rooms, group=None)[1]["other_rules"] == 0
    built = PL.build_all(rows, price=price, rooms=rooms)
    c, line, _ = next(x for x in built if x[0].map == "park")
    assert sorted(m.match_id for cl in next(x[2] for x in built if x[0].map == "park") for m in cl.members) == \
        ["m1", "m10"]
    pro = line.meta["pro"]
    assert pro["params"]["min_rounds"] == PL.MIN_ROUNDS == 10
    assert pro["filter"] == {"group": "Arena/Default", "min_rounds": 10, "boss_rooms": PL.BOSS_ROOMS, "dropped": n}
    assert "bloonarius" in PL.BOSS_ROOMS and "zomg" not in PL.BOSS_ROOMS
    assert pro["members"][0]["last_round"] == 12


def test_cli_report_prints_the_gate(tmp_path, capsys):
    pytest.importorskip("bloonsim.data.gamedata")
    from bloonsim.data import gamedata

    try:
        gamedata.load_game_data()
    except Exception:  # noqa: BLE001
        pytest.skip("game data not available")
    rows = [player_a(), {**player_b(), "last_round": 6}, _boss({**player_a(), "match_id": "m7"})]
    t = tmp_path / "seq.json"
    t.write_text(json.dumps({"groups": {"Arena/Default": {"sequences": rows}}}))
    out = tmp_path / "plans"
    assert PL._main(["build", "--table", str(t), "--out", str(out), "--report"]) == 0
    text = capsys.readouterr().out
    assert "gate: 3 rows, 1 kept; dropped 2 (other rules 0 [group Arena/Default], boss room 1" in text
    assert "shorter than 10 rounds 1)" in text and "rooms: the rows' own only" in text and not out.exists()
    assert PL._main(["build", "--table", str(t), "--out", str(out), "--report", "--min-rounds", "4",
                     "--keep-boss-rooms"]) == 0
    assert "gate: 3 rows, 3 kept" in capsys.readouterr().out


def test_eco_windows_store_the_rate():
    """[pro-eco-rate] Each window's policy carries the smoothed eco-send rate of its first round (eco sends per
    member still playing, mean over rounds r-1..r+1 clipped to [first eco round, last], 2 decimals) as
    ``sends_per_round``; the windows without eco store none (a planner ``eco_toggle`` turning one on must not get a
    quota of zero). [pro-openings] The openings carry no eco windows; :func:`eco_windows` builds the full recorded
    lines' (one member) and is checked on the members directly."""
    eight = [PL.seq_row({**r, "last_round": 8}) for r in (player_a(), player_b())]  # the park cluster's members
    assert [(w.from_round, w.policy.sends_per_round) for w in PL.eco_windows(eight, EcoPolicy())] == [
        (0, None), (3, 2.0), (6, 0.17)]
    members = [PL.seq_row(r) for r in (player_a(), player_b(), {**player_b(), "match_id": "m9", "eco_sends": [
        _eco(3, 450.0)]})]
    ws = PL.eco_windows(members, EcoPolicy())
    assert ws[1].from_round == 3 and ws[1].policy.sends_per_round == 1.5  # r3 5/3, r4 4/3: mean 1.5


def _eco_member(counts, last_round):
    """One planted member: ``counts`` = {round: eco sends}."""
    eco = [_eco(r, 400.0) for r, n in sorted(counts.items()) for _ in range(n)]
    return PL.seq_row(_row("e1", 0, 1.0, "win", [], eco, last_round=last_round))


def _windows(counts, last_round):
    return [(w.from_round, w.policy.enabled, w.policy.sends_per_round)
            for w in PL.eco_windows([_eco_member(counts, last_round)], EcoPolicy())]


def test_eco_rate_is_smoothed_over_three_rounds():
    """1, 3, 2 sends in r2-r4: the smoothed rates 2.0, 2.0, 2.5 make one window storing 2.0 (raw: 1.0, and a
    factor-3 split at r3)."""
    assert _windows({2: 1, 3: 3, 4: 2}, 4) == [(0, False, None), (2, True, 2.0)]


def test_a_short_eco_gap_stays_inside_the_window():
    """No send in r5 (one round), or in r5-r6 (two; smoothed 0.67 there): the gap stays inside the r2 eco window."""
    two = {r: 2 for r in (2, 3, 4, 6, 7, 8, 9, 10)}
    assert _windows(two, 10) == [(0, False, None), (2, True, 2.0)]
    assert _windows({r: 2 for r in (2, 3, 4, 7, 8, 9, 10)}, 10) == [(0, False, None), (2, True, 2.0)]


def test_a_three_round_gap_opens_an_off_window():
    """No send in r5-r7: a deliberate stop, an off window; eco again from r8 (smoothed (0 + 2 + 2) / 3)."""
    counts = {r: 2 for r in (2, 3, 4, 8, 9, 10)}
    assert _windows(counts, 10) == [(0, False, None), (2, True, 2.0), (5, False, None), (8, True, 1.33)]


def test_kept_back_cash_is_no_reserve_and_no_boundary():
    """The pro's kept-back cash swinging by more than a payout every round ($800, $534, $870, $407: how rich the pro
    was) opens no window and keeps nothing back: one eco window, reserve 0."""
    cash = {2: 900.0, 3: 634.0, 4: 970.0, 5: 507.0}
    eco = [_eco(r, c) for r, c in cash.items() for _ in range(2)]
    ws = PL.eco_windows([PL.seq_row(_row("e2", 0, 1.0, "win", [], eco, last_round=5))], EcoPolicy())
    assert [(w.from_round, w.policy.enabled, w.reserve) for w in ws] == [(0, False, 0.0), (2, True, 0.0)]


def test_a_trailing_off_window_is_dropped():
    """Eco r2-r6, data to r9: the off run r7-r9 starts within 3 rounds of the end, so the eco window runs to the end
    of the game; with data to r12 (off from r7, 5 rounds before the end) the stop is kept."""
    counts = {r: 2 for r in range(2, 7)}
    assert _windows(counts, 9) == [(0, False, None), (2, True, 2.0)]
    assert _windows(counts, 12) == [(0, False, None), (2, True, 2.0), (7, False, None)]
    assert _windows({}, 9) == [(0, False, None)]  # no eco at all: the first window stays off


def test_eco_rate_round_trips_through_the_stored_line(tmp_path):
    """``sends_per_round`` is written to and read from the line JSON (``EcoWindow.policy``); a policy without it
    (None) writes no key, so every line stored before it serialises unchanged. [pro-openings] A stored opening has
    one eco window without a quota (before: the members' windows, ``[None, 2.0, 0.17]``)."""
    from bloonsim.decision.lines import is_opening, line_from_dict, line_to_dict, strategy_line
    from bloonsim.players.scripted import config_from_dict

    built = PL.build_all([player_a(), player_b()], price=price)
    PL.write_lines(built, tmp_path)
    d = json.loads((tmp_path / "park" / f"{KEY}.json").read_text())
    assert len(d["eco"]) == 1 and "sends_per_round" not in d["eco"][0]["policy"] and d["eco"][0]["from_round"] == 0
    assert [st["min_cash"] for st in d["build"]] == [300.0, 600.0, 150.0, 150.0, 300.0, 300.0]  # [pro-opening-cash]
    back = load_line(tmp_path / "park" / f"{KEY}.json")
    assert [w.policy.sends_per_round for w in back.eco] == [None] and is_opening(back)
    meta = strategy_line("meta", rushes=False)
    dm = line_to_dict(meta)
    assert all("sends_per_round" not in w["policy"] for w in dm["eco"]) and "sends_per_round" not in dm["base"]["eco"]
    assert line_from_dict(dm) == meta
    cfg = config_from_dict({"towers": ["DartMonkey"], "eco": {"sends_per_round": 1.5}})
    assert cfg.eco.sends_per_round == 1.5
    w = replace(meta.eco[0], policy=replace(meta.eco[0].policy, sends_per_round=1.25))
    two = replace(meta, eco=(w,))
    assert line_from_dict(json.loads(json.dumps(line_to_dict(two)))) == two


def _with_spots(row, spots):
    """``row`` with ``spots[k]`` = (x, y) on its k-th place step (the ``sequences`` place-step ``x`` / ``y``)."""
    row = dict(row)
    places = iter(spots)
    row["steps"] = [dict(s, **dict(zip(("x", "y"), next(places)))) if s["kind"] == "place" else s
                    for s in row["steps"]]
    return row


def test_place_steps_carry_the_medoids_spot_and_side():
    """[pro-line-spots] A per-map line's place steps carry the medoid's recorded spot (``position``) and side
    (``position_side``); ``book_slot`` stays (the fallback). The pooled line carries none (its medoid's map is not
    the map it is played on); a medoid step without a recorded spot carries none."""
    a = _with_spots(player_a(), [(30.0, 40.0), (55.5, 60.0), (5.0, 5.0)])
    b = _with_spots(player_b(), [(99.0, 99.0), (98.0, 98.0)])
    s = PL.seq_row(a)
    assert (s.steps[0].x, s.steps[0].y, s.steps[2].x) == (30.0, 40.0, None)
    built = PL.build_all([a, b], price=price)
    line = next(ln for c, ln, _ in built if c.map == "park")
    places = [st for st in line.build if st.kind == "place"]
    assert [(st.tower, st.position, st.position_side, st.book_slot) for st in places] == [
        ("BananaFarm", (30.0, 40.0), "left", 0), ("NinjaMonkey", (55.5, 60.0), "left", 0)]
    assert all(st.position is None and st.position_side is None for st in line.build if st.kind != "place")
    assert [st.build_step().position_side for st in places] == ["left", "left"]
    pool = next(ln for c, ln, _ in built if c.map == "")
    assert all(st.position is None and st.position_side is None for st in pool.build)
    # the medoid (m1) without spots: none, though the other member has them
    line2 = next(ln for c, ln, _ in PL.build_all([player_a(), b], price=price) if c.map == "park")
    assert all(st.position is None and st.position_side is None for st in line2.build)


def test_position_side_round_trips_and_is_omitted_while_none(tmp_path):
    """``position_side`` is written while set and read back; a step without it writes no key, so every line stored
    before it (and the meta strategy's line) serialises unchanged."""
    from bloonsim.decision.lines import line_from_dict, line_to_dict, strategy_line

    a = _with_spots(player_a(), [(30.0, 40.0), (55.5, 60.0), (5.0, 5.0)])
    PL.write_lines(PL.build_all([a, player_b()], price=price), tmp_path)
    d = json.loads((tmp_path / "park" / f"{KEY}.json").read_text())
    assert [(st["position"], st.get("position_side")) for st in d["build"] if st["kind"] == "place"] == [
        ([30.0, 40.0], "left"), ([55.5, 60.0], "left")]
    assert all("position_side" not in st for st in d["build"] if st["kind"] != "place")
    back = load_line(tmp_path / "park" / f"{KEY}.json")
    assert back.build[0].position == (30.0, 40.0) and back.build[0].position_side == "left"
    assert back.to_config().build[0].position_side == "left"
    dp = json.loads((tmp_path / "_pool" / f"{KEY}.json").read_text())
    assert all("position_side" not in st for st in dp["build"])
    meta = strategy_line("meta", rushes=False)
    dm = line_to_dict(meta)
    assert all("position_side" not in st for st in dm["build"]) and line_from_dict(dm) == meta


def test_a_stale_tables_file_is_refused(tmp_path):
    """``load_rows`` refuses a tables file of another ``TABLES_VERSION`` (before 6 the place steps carry no x / y);
    a hand-made table without a version is read."""
    from bloonsim.trace.dataset_tables import TABLES_VERSION

    rows = [player_a()]
    for v, ok in ((TABLES_VERSION - 1, False), (TABLES_VERSION, True), (None, True)):
        t = tmp_path / f"t{v}.json"
        d = {"groups": {PL.GROUP: {"sequences": rows}}}
        if v is not None:
            d["version"] = v
        t.write_text(json.dumps(d))
        if ok:
            assert PL.load_rows(table=t)[0] == rows
        else:
            with pytest.raises(ValueError, match="tables version"):
                PL.load_rows(table=t)


def test_two_lines_of_one_cluster_keep_the_steps():
    """A third member with the medoid's keys and other timings joins the cluster: the medoid and so the build order
    stay, only the gates move (the line can replace the other mid-match, ``LineMixin.replace_line``)."""
    c1, l1, _ = _top([player_a(), player_b()])
    a3 = player_a()
    a3.update(match_id="m5", weight=0.5, result=None)
    a3["steps"] = [dict(s, r=s["r"] + 2) for s in a3["steps"]]
    c2, l2, _ = _top([player_a(), player_b(), a3])
    assert len(c2.members) == 3 and c2.id == c1.id
    assert ensure_steps_match(l1.build, l2.build) and l1.build != l2.build


def test_writer_layout_and_provenance(tmp_path):
    built = PL.build_all([player_a(), player_b()], price=price, dataset={"dir": "synthetic", "manifest_sha256": "x"})
    paths = PL.write_lines(built, tmp_path)
    assert sorted(p.relative_to(tmp_path).as_posix() for p in paths) == [f"_pool/{KEY}.json", f"park/{KEY}.json"]
    d = json.loads((tmp_path / "park" / f"{KEY}.json").read_text())
    assert "eval" not in d["meta"] and "eval_config" not in d["meta"]
    pro = d["meta"]["pro"]
    assert pro["cluster"] == f"park/{KEY}/c0" and pro["loadout_key"] == KEY and pro["gates"] == "arena"
    assert pro["medoid"] == {"match_id": "m1", "slot": 0} and pro["weight"] == 1.25
    assert [(m["match_id"], m["rank"], m["weight"]) for m in pro["members"]] == [("m1", 10, 1.0), ("m2", 11, 0.25)]
    assert pro["dataset"]["manifest_sha256"] == "x"
    back = load_line(tmp_path / "park" / f"{KEY}.json")
    assert back == built[[c.map for c, _, _ in built].index("park")][1]


def test_planner_resolves_the_written_line(tmp_path):
    from bloonsim.decision.planner import Planner

    PL.write_lines(PL.build_all([player_a(), player_b()], price=price), tmp_path)
    p = Planner(pro_dir=str(tmp_path))
    line = p.line_for("park", LOADOUT)
    assert line.name == f"pro_park_{KEY}" and p.source == f"pro:park/{KEY}"
    pooled = p.line_for("the_rift", LOADOUT)
    assert pooled.name == f"pro__pool_{KEY}"


def test_planner_plays_an_opening_with_the_players_own_eco(tmp_path):
    """[pro-openings] The Planner replaces an opening's placeholder eco window by the player's own default eco
    (``lines.bot_line``); the build order is the opening's. A line that is not an opening keeps its own eco
    (``test_loadouts.test_planner_line_for_resolves_map_then_pool_then_fallback``). [B1 2026-11-05] Whatever base
    the player names, the eco is never a hand-built strategy's (``easy``'s differs from the bot's)."""
    from bloonsim.decision.lines import bot_line, strategy_line
    from bloonsim.decision.planner import Planner

    PL.write_lines(PL.build_all([player_a(), player_b()], price=price), tmp_path)
    stored = load_line(tmp_path / "park" / f"{KEY}.json")
    for fallback in ("none", "meta", "easy"):
        p = Planner(pro_dir=str(tmp_path), fallback=fallback)
        line = p.line_for("park", LOADOUT)
        assert line.eco == bot_line().eco and line.build == stored.build, fallback
        assert line.to_config().eco == bot_line().eco[0].policy
    assert strategy_line("easy").eco != bot_line().eco
    # no pro line for the loadout: no line prior, never the strategy's build
    other = ("DartMonkey", "TackTower", "BombTower")
    p = Planner(pro_dir=str(tmp_path), plans_dir=str(tmp_path / "none"), fallback="meta")
    line = p.line_for("park", other)
    assert p.source == "none" and line.build == () and line.towers == other


def test_opponent_scripts_live_in_eval_opponents():
    """[B1 2026-11-05] The hand-built scripts are the headless OPPONENT scripts in ``bloonsim/eval/opponents``
    (``players/strategies`` is gone); the bot's base (``decision/bot_base.json``) has no build and no rush."""
    from bloonsim.decision.config import SearchConfig
    from bloonsim.decision.lines import BOT_BASE, bot_config
    from bloonsim.players import scripted as S

    assert S.OPPONENT_DIR.parts[-2:] == ("eval", "opponents")
    assert S.available_strategies() == ("bank_farmer", "checkpoint_banker", "easy", "meta")
    assert S.opponent_script("meta") == S.OPPONENT_DIR / "meta.json" and S.opponent_script("meta").is_file()
    assert not (Path(S.__file__).with_name("strategies")).exists()
    assert S.load_strategy("meta").build  # the opponent keeps its script
    assert SearchConfig().base == BOT_BASE == "none"
    cfg = bot_config()
    assert cfg.build == () and cfg.all_rushes() == () and cfg.name == "none"


def test_cluster_window_is_settable(monkeypatch):
    """[pro-openings] ``set_cluster_params`` / ``build --k --k0 --max-edit``: player_other differs from player_a in
    the first purchase, so the two never merge; players a and b share six purchases and differ by one edit later: at
    K=12 / E=2 they merge, at K=12 / E=0 they do not, at K=6 they merge regardless of the edit budget."""
    a, b, o = PL.seq_row(player_a()), PL.seq_row(player_b()), PL.seq_row(player_other())
    monkeypatch.setattr(PL, "K", PL.K)
    monkeypatch.setattr(PL, "K0", PL.K0)
    monkeypatch.setattr(PL, "MAX_EDIT", PL.MAX_EDIT)
    assert PL.same_cluster(a, b) and not PL.same_cluster(a, o)
    PL.set_cluster_params(max_edit=0)
    assert (PL.K, PL.K0, PL.MAX_EDIT) == (12, 6, 0) and not PL.same_cluster(a, b)
    PL.set_cluster_params(k=6, k0=3)
    assert (PL.K, PL.K0, PL.MAX_EDIT) == (6, 3, 0) and PL.same_cluster(a, b) and not PL.same_cluster(a, o)
    with pytest.raises(ValueError):
        PL.set_cluster_params(k0=9)
    c = PL.cluster([a, b, o], map_name="park", key=KEY)
    assert [len(x.members) for x in c] == [2, 1]
    line = PL.build_line(c[0], price=price)
    # [pro-openings] rate_factor left the params (no eco windows); opening_k / min_rounds joined them.
    # [pro-opening-cash] min_cash_cap is back (the steps keep the capped recorded cash); "min_cash": 0 without it
    assert line.meta["pro"]["params"] == {"K": 6, "K0": 3, "max_edit": 0, "opening_k": PL.OPENING_K,
                                          "min_rounds": PL.MIN_ROUNDS, "never_round": PL.NEVER_ROUND,
                                          "min_cash_cap": PL.MIN_CASH_CAP}
    off = PL.build_line(c[0], price=price, opening_min_cash=False)
    assert off.meta["pro"]["params"]["min_cash"] == 0 and "min_cash_cap" not in off.meta["pro"]["params"]


def test_report_lists_clusters():
    txt = PL.report(PL.build_all([player_a(), player_b(), player_other()], price=price))
    assert f"park {KEY}: 3 players, 2 clusters" in txt and f"park/{KEY}/c1" in txt


def test_cli_build_from_a_table(tmp_path, capsys):
    pytest.importorskip("bloonsim.data.gamedata")
    from bloonsim.data import gamedata

    try:
        gamedata.load_game_data()
    except Exception:  # noqa: BLE001
        pytest.skip("game data not available")
    t = tmp_path / "seq.json"
    t.write_text(json.dumps({"groups": {"Arena/Default": {"sequences": [player_a(), player_b()]}}}))
    out = tmp_path / "plans"
    assert PL._main(["build", "--table", str(t), "--out", str(out), "--no-pool"]) == 0
    assert (out / "park" / f"{KEY}.json").is_file() and not (out / "_pool").exists()
    assert "saved" in capsys.readouterr().out


# ---------------------------------------------------------------------------------------------------- evaluate

def _write_pro(root):
    """Three pro lines under ``root``: park/KEY (2 members), mine/KEY (1 member), _pool/KEY (2 members)."""
    rows = [player_a(), player_b(), {**player_other(), "match_id": "m4", "map": "mine"}]
    return PL.write_lines(PL.build_all(rows, price=price), root)


def _fake_line_eval(m, *, held=True):
    from bloonsim.decision.planner import CheckpointResult, LineEval, TrajResult

    cps = tuple(CheckpointResult(round=r, tick=100 * r, lives=150, opp_cash=500.0, cash_bound=900.0, held=held or r < 8,
                                 worst="" if held else "10xPink|allout", worst_lost=0 if held else 40, worst_dead=False,
                                 worst_unresolved=False, tolerance=20, forks=12, fork_ticks=1000, evaluated=5,
                                 plans_total=5) for r in (4, 8))
    adv = TrajResult(kind="adversary", map_name=m, side=0, winner=None, reason=None, end_round=30, end_tick=9000,
                     lives=(150, 150), probes=(), checkpoints=cps, forks=24, fork_ticks=2000, wall_s=2.5)
    return LineEval(map_name=m, trajs=(adv,))


class FakeEvaluate:
    """An ``evaluate_lines`` stand-in: records the calls; a call containing a line named in ``fail`` raises
    ``PlanError`` (as the real one does for the whole call)."""

    def __init__(self, fail=()):
        self.fail = set(fail)
        self.calls = []

    def __call__(self, items, ecfg, *, workers=8, gd=None):
        from bloonsim.decision.planner import PlanError

        self.calls.append([(ln.name, m) for ln, m in items])
        for ln, m in items:
            if ln.name in self.fail:
                raise PlanError("native", f"adversary trajectory of {ln.name!r} on {m}: boom", "trace")
        return [_fake_line_eval(m) for _, m in items]


def _snap(root):
    return {p.relative_to(root).as_posix(): p.read_text() for p in sorted(root.rglob("*.json"))}


def test_evaluate_writes_eval_into_the_pro_lines(tmp_path, capsys):
    from bloonsim.decision.planner import EvalConfig, eval_config_from_dict

    root = tmp_path / "pro"
    _write_pro(root)
    before = {p: load_line(root / p) for p in _snap(root)}
    fake = FakeEvaluate()
    rep = tmp_path / "rep.md"
    assert PL._main(["evaluate", "--plans-dir", str(root), "--batch", "2", "--report", str(rep)], evaluate=fake) == 0
    # per-map lines first (path order), then the pool; batches of two; pool lines judged on park
    assert fake.calls == [[(f"pro_mine_{KEY}", "mine"), (f"pro_park_{KEY}", "park")], [(f"pro__pool_{KEY}", "park")]]
    out = capsys.readouterr().out
    assert "evaluated 2/3, wall" in out and "evaluated 3/3, wall" in out
    for rel, old in before.items():
        line = load_line(root / rel)
        assert line == old and ensure_steps_match(line.build, old.build)  # same line, only meta grew
        meta = line.meta
        assert meta["pro"] == old.meta["pro"]
        assert meta["eval"]["start"] == meta["eval"]["best"] and meta["eval"]["best"]["checkpoints"]
        assert all(c["complete"] is True for c in meta["eval"]["best"]["checkpoints"])
        assert eval_config_from_dict(meta["eval_config"]) == EvalConfig() and "no search" in meta["eval_note"]
        assert ("eval_map" in meta) == rel.startswith("_pool/")
    assert load_line(root / "_pool" / f"{KEY}.json").meta["eval_map"] == "park"
    md = rep.read_text()
    rows = [x for x in md.splitlines() if x.startswith("| ") and not x.startswith("| line")]
    assert len(rows) == 3 and rows[0].startswith(f"| mine/{KEY}.json | mine | 1 | 0.5 | 0 | 0 |  | ")
    assert any(r.startswith(f"| _pool/{KEY}.json | park | 2 | 1.25 |") for r in rows)


def test_evaluate_dry_writes_nothing(tmp_path, capsys):
    root = tmp_path / "pro"
    _write_pro(root)
    snap = _snap(root)
    fake = FakeEvaluate()
    rep = tmp_path / "rep.md"
    assert PL._main(["evaluate", "--plans-dir", str(root), "--dry", "--report", str(rep)], evaluate=fake) == 0
    assert _snap(root) == snap and not fake.calls and not rep.exists()
    out = capsys.readouterr().out
    assert "3 pro lines to evaluate" in out and f"park/{KEY}.json on park" in out and f"_pool/{KEY}.json on park" in out


def test_evaluate_selection_flags(tmp_path):
    root = tmp_path / "pro"
    _write_pro(root)
    sel, skipped = PL.pro_entries(root, min_members=2)
    assert [e.rel for e in sel] == [f"park/{KEY}.json", f"_pool/{KEY}.json"] and [e.rel for e in skipped] == \
           [f"mine/{KEY}.json"]
    fake = FakeEvaluate()
    assert PL._main(["evaluate", "--plans-dir", str(root), "--min-members", "2"], evaluate=fake) == 0
    assert [n for c in fake.calls for n, _ in c] == [f"pro_park_{KEY}", f"pro__pool_{KEY}"]
    assert "eval" not in load_line(root / "mine" / f"{KEY}.json").meta
    assert [e.rel for e in PL.pro_entries(root, maps=["mine"])[0]] == [f"mine/{KEY}.json", f"_pool/{KEY}.json"]
    assert [e.rel for e in PL.pro_entries(root, pool=False)[0]] == [f"mine/{KEY}.json", f"park/{KEY}.json"]
    assert [e.rel for e in PL.pro_entries(root, per_map=False, pool_map="the_rift")[0]] == [f"_pool/{KEY}.json"]
    assert PL.pro_entries(root, per_map=False, pool_map="the_rift")[0][0].map == "the_rift"
    fake = FakeEvaluate()
    assert PL._main(["evaluate", "--plans-dir", str(root), "--limit", "1", "--dry"], evaluate=fake) == 0
    assert PL._main(["evaluate", "--plans-dir", str(root), "--pool-only", "--pool-map", "the_rift"],
                    evaluate=fake) == 0
    assert fake.calls == [[(f"pro__pool_{KEY}", "the_rift")]]
    assert load_line(root / "_pool" / f"{KEY}.json").meta["eval_map"] == "the_rift"


def test_evaluate_failure_leaves_the_file_unchanged(tmp_path, capsys):
    root = tmp_path / "pro"
    _write_pro(root)
    snap = _snap(root)
    fake = FakeEvaluate(fail={f"pro_park_{KEY}"})
    rep = tmp_path / "rep.md"
    assert PL._main(["evaluate", "--plans-dir", str(root), "--report", str(rep)], evaluate=fake) == 1
    # the failing batch is re-run line by line: the other two lines are still written
    assert fake.calls[0] == [(f"pro_mine_{KEY}", "mine"), (f"pro_park_{KEY}", "park"), (f"pro__pool_{KEY}", "park")]
    assert len(fake.calls) == 4
    after = _snap(root)
    assert after[f"park/{KEY}.json"] == snap[f"park/{KEY}.json"]
    assert after[f"mine/{KEY}.json"] != snap[f"mine/{KEY}.json"] and "eval" in load_line(root / "mine" / f"{KEY}.json").meta
    row = next(x for x in rep.read_text().splitlines() if x.startswith(f"| park/{KEY}.json"))
    assert "failed: native: adversary trajectory of" in row and "boom" in row
    assert f"failed park/{KEY}.json: native:" in capsys.readouterr().out


def test_reevaluation_keeps_the_previous_evaluation(tmp_path):
    root = tmp_path / "pro"
    _write_pro(root)
    (e,) = [x for x in PL.pro_entries(root)[0] if x.rel == f"park/{KEY}.json"]
    PL.evaluate_pro_lines([e], evaluate=FakeEvaluate(), log=lambda s: None)
    (e2,) = [x for x in PL.pro_entries(root)[0] if x.rel == f"park/{KEY}.json"]
    PL.evaluate_pro_lines([e2], evaluate=lambda items, ecfg, **kw: [_fake_line_eval(m, held=False) for _, m in items],
                          log=lambda s: None)
    meta = load_line(e.path).meta
    assert meta["eval"]["best"]["broken"] == 1 and meta["previous"]["eval"]["best"]["broken"] == 0
    assert meta["previous"]["name"] == f"pro_park_{KEY}"


def test_written_pro_lines_pass_the_stored_lines_budget_gate(tmp_path, monkeypatch):
    """The real ``test_planner.test_stored_lines_record_the_default_budget[plans/pro]`` on a temp plans directory
    (``lines.PLANS_DIR`` -> ``<tmp>/plans``): it fails before ``evaluate`` (no ``meta.eval``) and passes after."""
    import importlib.util
    from pathlib import Path

    from bloonsim.decision import lines

    spec = importlib.util.spec_from_file_location("_tp_gate", Path(__file__).with_name("test_planner.py"))
    tp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tp)
    root = tmp_path / "plans" / "pro"
    _write_pro(root)
    monkeypatch.setattr(lines, "PLANS_DIR", tmp_path / "plans")
    assert [(m, p.relative_to(root).as_posix()) for m, p in tp.stored_lines("plans/pro")] == [
        ("park", f"_pool/{KEY}.json"), ("mine", f"mine/{KEY}.json"), ("park", f"park/{KEY}.json")]
    with pytest.raises(AssertionError, match="not evaluated"):
        tp.test_stored_lines_record_the_default_budget("plans/pro")
    assert PL._main(["evaluate", "--plans-dir", str(root), "--pool-map", "the_rift"], evaluate=FakeEvaluate()) == 0
    assert tp.stored_lines("plans/pro")[0][0] == "the_rift"  # the pool line judged on its recorded map
    tp.test_stored_lines_record_the_default_budget("plans/pro")
    # a non-default finder budget is refused by the gate
    assert PL._main(["evaluate", "--plans-dir", str(root), "--vuln-forks", "32"], evaluate=FakeEvaluate()) == 0
    with pytest.raises(AssertionError):
        tp.test_stored_lines_record_the_default_budget("plans/pro")


# ---------------------------------------------------------------------------------------------------- engine

@pytest.mark.needs_game_data
def test_line_player_plays_the_pro_line_to_round_6(gd, tmp_path):
    """The generated opening, played by LinePlayer with its own loadout on both sides (a plumbing check, not an
    evaluation: an opening is six purchases and the LinePlayer builds nothing after them, so a mirror may well
    leak), reaches round 6 on park in a headless C++ match without a rejected action."""
    from bloonsim import fast

    if fast.extension_problem() is not None:
        pytest.skip("C++ extension not built")
    from bloonsim.match.config import Loadout
    from bloonsim.match.pool import PlayerSpec, meta_jobs, play_match

    built = PL.build_all([player_a(), player_b()], price=PL.price_from_gd(gd), pool=False)
    (path,) = PL.write_lines(built, tmp_path)
    line = load_line(path)
    job = meta_jobs(1, maps=("park",), max_round=6, seed=3)[0]
    lo = Loadout(tuple(line.towers))
    cfg = replace(job.config, loadouts=(lo, lo))
    spec = PlayerSpec(strategy=str(path), factory="bloonsim.decision.lines:line_player_factory")
    out = play_match(replace(job, config=cfg, players=(spec, spec), record_actions=True), gd)
    assert out.end_round >= 6, out
    assert out.actions > 0 and out.rejected == 0, out


# ---------------------------------------------------------------------------------------------------- full lines
# the reacting pro opponent's full recorded line (docs/decision/PRO_OPPONENT_REACTING_2026-10-31.md sections 3-4):
# a hand-made two-slot match record; its sequences row and rush events are those dataset_tables computes from it

def _act(tick, p, r, typ, **kw):
    return {"tick": tick, "p": p, "r": r, "dt": 30, "type": typ, "cash_before": kw.pop("cash", None),
            "income_before": 300.0, **kw}


def _send(tick, p, r, bloonset, cost, eco, *, camo=False, regen=False, dt=60, income=300.0):
    return {"tick": tick, "p": p, "r": r, "dt": dt, "bloonset": bloonset, "bloon": bloonset.rstrip("0123456789"),
            "count": 1, "camo": camo, "regen": regen, "cost": cost, "eco": eco, "arrive": tick + 1,
            "head": tick + 60, "end": tick + 150, "cash_before": 1000.0, "income_before": income}


def full_record():
    """Slot 0 (left, the pro under test; lottery tower MonkeySub): Ninja r1 ($650 before, price 400: capped at
    600), its upgrade r2, its path-1 upgrade at tick 2200 (inside slot 1's eco-only send cluster), a MonkeySub (the
    lottery tower) and its upgrade, a farm and its upgrade inside slot 1's rush window (reactive), Strong targeting
    r8 and a sale r8 (outside). Sends: an eco-only cluster r2 (ticks 1000-1100), eco r4, a rush r7 (2 x Ceramic, then
    a camo Ceramic). Slot 1: a farm r1, an eco-only cluster r3 (2000-2100), a Rainbow rush r6 (4800-4900: spawning
    4860-5050, window to 6850)."""
    lot = LOADOUT + ["MonkeySub"]
    acts = [_act(300, 1, 1, "PlaceTower", tower=0, tower_type="BananaFarm", x=500.0, y=40.0, cash=650.0),
            _act(600, 0, 1, "PlaceTower", tower=0, tower_type="NinjaMonkey", x=100.0, y=200.0, cash=650.0),
            _act(900, 0, 2, "UpgradeTower", tower=0, tower_type="NinjaMonkey", path=0, tier=1, cash=320.0),
            _act(1500, 0, 3, "PlaceTower", tower=1, tower_type="MonkeySub", x=150.0, y=90.0, cash=500.0),
            _act(1600, 0, 3, "UpgradeTower", tower=1, tower_type="MonkeySub", path=0, tier=1, cash=400.0),
            _act(2200, 0, 3, "UpgradeTower", tower=0, tower_type="NinjaMonkey", path=1, tier=1, cash=2000.0),
            _act(5000, 0, 6, "PlaceTower", tower=2, tower_type="BananaFarm", x=60.0, y=30.0, cash=900.0),
            _act(5050, 0, 6, "ActivatePower", power="TowerPower_Boost", category="Tower"),
            _act(5100, 0, 6, "UpgradeTower", tower=2, tower_type="BananaFarm", path=0, tier=1, cash=700.0),
            _act(8000, 0, 8, "SetTargeting", tower=0, tower_type="NinjaMonkey", mode="Strong"),
            _act(8500, 0, 8, "SellTower", tower=0, tower_type="NinjaMonkey")]
    sends = [_send(1000, 0, 2, "GroupedRed1", 150.0, 10.0), _send(1100, 0, 2, "GroupedRed1", 150.0, 10.0),
             _send(2000, 1, 3, "GroupedRed1", 150.0, 10.0), _send(2100, 1, 3, "GroupedRed1", 150.0, 10.0),
             _send(3000, 0, 4, "GroupedRed1", 150.0, 10.0),
             _send(4800, 1, 6, "RainbowGroup1", 400.0, 0.0), _send(4850, 1, 6, "RainbowGroup1", 400.0, 0.0),
             _send(4900, 1, 6, "RainbowGroup1", 400.0, 0.0),
             _send(7000, 0, 7, "CeramicGroup1", 500.0, 0.0, dt=400), _send(7100, 0, 7, "CeramicGroup1", 500.0, 0.0),
             _send(7150, 0, 7, "CeramicGroup1", 600.0, 0.0, camo=True)]
    sends.sort(key=lambda s: (s["tick"], s["p"]))
    return {"match_id": "FULL1", "map": "park", "kind": "battles_tv_replay", "mode": "Arena", "ruleset": "Default",
            "room": {"name": "ZOMG Arena", "icon": None}, "sides": ["left", "right"], "sends_attributed": True,
            "tick_offset": 0, "lottery_tower": True, "ticks": [0, 9000],
            "result": {"winner": 0, "final_round": 8},
            "round_state": {"0": {str(r): {} for r in range(1, 9)}, "1": {str(r): {} for r in range(1, 9)}},
            "lives": {"0": [[0, 150]], "1": [[0, 150]]},
            "players": [{"slot": 0, "side": "left", "towers": lot, "name": "HAZE", "rank": 3, "lottery": "MonkeySub"},
                        {"slot": 1, "side": "right", "towers": OTHER_FULL, "name": "OPP", "rank": None,
                         "lottery": None}],
            "actions": acts, "sends": sends}


OTHER_FULL = ["BananaFarm", "BoomerangThrower", "NinjaMonkey"]


def full_price(kind, tower, path, tier):
    return {"place": 400.0, "upgrade": 300.0}.get(kind)


def test_full_line_keeps_the_recorded_plan_and_drops_the_reactions():
    # eco_schedule=False: these tests check the eco-window form of the full line (the proline opponent's default is
    # the eco schedule, tests/decision/test_proline_eco.py)
    line = PL.full_line(full_record(), 0, price=full_price, dataset={"dir": "synthetic"}, eco_schedule=False)
    b = line.build
    # Ninja, its upgrade, its path-1 upgrade (the opponent's eco-only cluster is no rush), Strong, the sale: the
    # MonkeySub (lottery) and its upgrade dropped, the farm and its upgrade (in the Rainbow rush's window) reactive
    assert [(s.kind, s.ref, s.tower, s.path, s.mode) for s in b] == [
        ("place", "t0", "NinjaMonkey", 0, ""), ("upgrade", "t0", "", 0, ""), ("upgrade", "t0", "", 1, ""),
        ("target", "t0", "", 0, "Strong"), ("sell", "t0", "", 0, "")]
    assert [s.min_round for s in b] == [1, 2, 3, 8, 8]
    assert all(s.by_round == PL.NEVER_ROUND and s.deadline() == PL.NEVER_ROUND for s in b)  # never urgent
    # min_cash = the recorded cash_before, capped at 1.5 x the price (place 400 -> 600; upgrade 300 -> 450)
    assert [s.min_cash for s in b] == [600.0, 320.0, 450.0, 0.0, 0.0]
    assert b[0].position == (100.0, 200.0) and b[0].position_side == "left" and b[0].book_slot == 0
    assert line.towers == tuple(LOADOUT)  # the record's loadout without its lottery tower, in record order
    pro = line.meta["pro"]
    assert (pro["match_id"], pro["slot"], pro["name"], pro["rank"], pro["side"]) == ("FULL1", 0, "HAZE", 3, "left")
    assert pro["reactive_steps"] == 2
    assert pro["steps"] == {"recorded": 9, "reactive": 2, "outside_loadout": 1, "dependent": 1, "other": 0,
                            "kept": 5, "reactive_share": round(2 / 9, 4)}
    assert pro["rush_events"] == {"own": 2, "eco_only": 1, "rushes": 1, "rounds": [7], "opponent": 1,
                                  "opponent_eco_only": 1}
    assert pro["opp_rush_windows"] == [[4860, 5050 + 1800]]
    # the eco windows are those of the one-member row
    from bloonsim.trace import dataset_tables as DT

    row = DT.sequences([full_record()], {"FULL1": (0,)})[0]
    assert line.eco == PL.eco_windows([PL.seq_row(row)], PL.bot_line().eco[0].policy)  # [B1] never meta's
    assert [(w.from_round, w.policy.enabled, w.policy.sends_per_round) for w in line.eco] == [
        (0, False, None), (2, True, 1.0), (4, True, 0.33)]


def test_full_line_schedules_the_recorded_rush():
    line = PL.full_line(full_record(), 0, price=full_price, eco_schedule=False)
    (r,) = line.base.rushes  # the eco-only cluster of round 2 makes no rush
    assert r.round == 7 and r.min_cash == 0.0 and r.max_wait_s == PL.RUSH_MAX_WAIT_S
    assert r.delay_s == round(400 / 60, 2) and r.window_s == round(150 / 60 + PL.RUSH_WINDOW_SLACK_S, 2)
    assert [(s.bloonset, s.camo, s.regrow, s.count) for s in r.sends] == [
        ("CeramicGroup1", False, False, 2), ("CeramicGroup1", True, False, 1)]
    assert not r.bloon_boost and r.sell_refs == ()
    assert line.to_config().all_rushes() == (r,)  # the scripted rush machinery plays it
    assert line.without_rushes().base.rushes == ()


def test_full_line_literal_rule_counts_eco_only_clusters():
    line = PL.full_line(full_record(), 0, price=full_price, eco_rushes=True, eco_schedule=False)
    pro = line.meta["pro"]
    # slot 1's eco-only cluster is an opponent window now: the path-1 upgrade at tick 2200 is a reaction too
    assert pro["reactive_steps"] == 3 and len(line.build) == 4
    assert pro["rush_events"]["rushes"] == 2 and pro["rush_events"]["opponent"] == 2
    assert line.base.rushes[0].sends[0].bloonset == "GroupedRed1" and line.base.rushes[0].sends[0].count == 2


def test_full_line_of_the_other_slot_and_the_round_trip(tmp_path):
    line = PL.full_line(full_record(), 1, price=full_price, eco_schedule=False)
    assert [(s.kind, s.tower) for s in line.build] == [("place", "BananaFarm")]
    assert line.build[0].position_side == "right" and line.meta["pro"]["reactive_steps"] == 0
    assert [r.round for r in line.base.rushes] == [6]  # its Rainbow rush; its eco-only cluster is none
    p = PL._save_atomic(line, PL.full_line_path("FULL1", 1, tmp_path))
    assert p.name == "FULL1_1.json" and load_line(p) == line and load_line(p).base.rushes == line.base.rushes
    assert [x.name for x in tmp_path.iterdir()] == ["FULL1_1.json"]  # no temporary file left


def test_full_refs_and_the_builder_cli(tmp_path, monkeypatch, capsys):
    assert PL.parse_full_ref("pro_full:DUAATBU/1") == ("DUAATBU", 1) == PL.parse_full_ref("DUAATBU/1")
    for bad in ("pro_full:DUAATBU", "pro_full:/1", "pro_full:X/2"):
        with pytest.raises(ValueError):
            PL.parse_full_ref(bad)
    ds = tmp_path / "ds"
    ds.mkdir()
    (ds / "matches.jsonl").write_text(json.dumps(full_record()) + "\n", encoding="utf-8")
    monkeypatch.setattr(PL, "record_price", lambda rec: full_price)
    monkeypatch.setattr(PL, "PRO_FULL_DIR", tmp_path / "pro_full")
    out = tmp_path / "out"
    assert PL._main(["full", "--match", "FULL1", "--slot", "0", "--dataset", str(ds), "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "FULL1/0 park left 'HAZE'" in text and "steps 5 kept of 9 (reactive 2 = 22%" in text
    line = load_line(out / "FULL1_0.json")
    assert line == PL.full_line(full_record(), 0, price=full_price)
    assert line.meta["pro"]["dataset"]["dir"] == "ds"
    assert PL._main(["full", "--match", "NOPE", "--slot", "0", "--dataset", str(ds), "--out", str(out)]) == 1
    # resolve_line: a pro_full ref is built on demand into PRO_FULL_DIR, then read from there
    got, src = PL.resolve_line("pro_full:FULL1/1", dataset=ds)
    assert src == "pro_full:FULL1/1" and (tmp_path / "pro_full" / "FULL1_1.json").is_file()
    assert got == PL.full_line(full_record(), 1, price=full_price)
    again, src2 = PL.resolve_line(str(out / "FULL1_0.json"))
    assert again == line and src2 == str(out / "FULL1_0.json")
    with pytest.raises(FileNotFoundError):
        PL.resolve_line(str(tmp_path / "missing.json"))
