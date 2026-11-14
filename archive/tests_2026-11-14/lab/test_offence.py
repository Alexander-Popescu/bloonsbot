"""[T5] The OffenceLab (``bloonsim/lab/offence.py``): the RUSH table from forks on his field.

Boards: Park matches on the full-tick C++ engine driven to round 13 (both sides on a deep life pool while driving,
then 150 lives each): we hold two farms and a Dart Monkey and $4,050; he holds a light defence that holds the
natural round (two 2-2 Darts, a 2-2 Tack, his power uses spent) on the weak board and five tier-4 towers on the
strong one. The kill assertions run with the identity calibration (real death iff the fork's excess >= 0: the
lab's forks and branch logic); the packaged table is checked to map the same forks cell by cell (its r11-15 band
caps P(kill) at 0.3125 per branch and 0.4795 for kill_all, so no r13 row reaches 0.5 under it). The forks run in
process (one or two rows per test); the timing test runs a full refresh of the weak board on a 2-worker pool."""

from __future__ import annotations

import json
import time
import warnings

import pytest

pytestmark = pytest.mark.needs_game_data

TOWERS = ("DartMonkey", "TackTower", "BananaFarm")
LIVES = 150
CASH = 4050.0
_STATES: dict[str, object] = {}

#: the boards: his defence (type, wanted p1, wanted p2) and farms
HIS = {"weak": ([("DartMonkey", 2, 2), ("TackTower", 2, 2), ("DartMonkey", 2, 2)], [(1, 0)]),
       "strong": ([("TackTower", 4, 2), ("TackTower", 4, 2), ("TackTower", 4, 2), ("DartMonkey", 4, 2),
                   ("DartMonkey", 4, 2)], [(1, 0)])}
OURS = ([("DartMonkey", 2, 2)], [(2, 0), (1, 0)])


def _place(m, gd, side, typ):
    from bloonsim.maps_ai.placement import FieldGeometry, SpotPlanner, footprint_for, placement_candidates
    from bloonsim.match.actions import PlaceTower

    ms = m.state
    sd = ms.sides[side]
    if typ == "BananaFarm":
        sp = SpotPlanner(FieldGeometry.from_game_data(gd, sd.map_name, sd.map_side, TOWERS), 8.0)
        occ = [(sp.geom.footprints.get(x.type_name) or footprint_for(gd, x.type_name), (float(x.x), float(x.y)))
               for x in sd.towers.values() if x.kind == "tower"]
        p = sp.choose(typ, "farm", 0.0, occ)
        assert p is not None
        act = PlaceTower(typ, float(p[0]), float(p[1]))
    else:
        c = placement_candidates(ms, gd, side, (typ,))
        assert c, typ
        act = c[0][1]
    before = set(sd.towers)
    m.submit(side, [act])
    m.step(1)
    ids = [i for i, t in m.state.sides[side].towers.items() if i not in before and t.kind == "tower"]
    assert len(ids) == 1, (typ, ids)
    return ids[0]


def _combo(gd, typ, p1, p2):
    """The wanted tiers, or the nearest legal combo below them (path 1 kept highest)."""
    legal = getattr(gd.towers[typ], "legal_combos", None)
    if not legal:
        return p1, p2
    for b in range(p2, -1, -1):
        if (p1, b) in legal:
            return p1, b
    return max((c for c in legal if c[0] <= p1), key=lambda c: (c[0], c[1]))


def _upgrade(m, gd, side, tid, p1, p2):
    from bloonsim.match.actions import UpgradeTower

    t = m.state.sides[side].towers[tid]
    p1, p2 = _combo(gd, t.type_name, p1, p2)
    for path in (0,) * p1 + (1,) * p2:
        m.submit(side, [UpgradeTower(int(tid), path)])
        m.step(1)
    t = m.state.sides[side].towers[tid]
    assert (t.p1, t.p2) == (p1, p2), (t.type_name, t.upgrade_seq)


def board(gd, name):
    """The round-13 board ``name`` (cached; a fresh clone per call)."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state

    if name not in _STATES:
        cfg = MatchConfig(map_name="park", seed=7, core="cpp_full", loadouts=(Loadout(TOWERS), Loadout(TOWERS)))
        m = Match.new(cfg, gd)
        while m.result is None and m.state.round.current < 1:
            m.step(30)
        m.step(30)
        for side, (defence, farms) in ((0, OURS), (1, HIS[name])):
            m.state.players[side].lives = 100_000
            m.state.players[side].cash = float(m.state.players[side].cash) + 1e6
            for typ, p1, p2 in defence:
                _upgrade(m, gd, side, _place(m, gd, side, typ), p1, p2)
            for p1, p2 in farms:
                _upgrade(m, gd, side, _place(m, gd, side, "BananaFarm"), p1, p2)
            m.state.players[side].cash = 300.0
        while m.result is None and m.state.round.current < 13:
            m.step(30)
        assert m.result is None and m.state.round.current == 13
        m.state.players[0].cash = CASH
        m.state.players[1].cash = 400.0
        for side in (0, 1):
            m.state.players[side].lives = LIVES
        if name == "weak":  # nearly empty: his powers spent too
            for t in m.state.players[1].powers:
                t.uses = t.max_uses
        _STATES[name] = clone_state(m.state, drop_events=True)
    return clone_state(_STATES[name], drop_events=True)


def _belief(state, me, tick):
    from bloonsim.opponent.belief import Belief
    from bloonsim.opponent.types import load_types

    return Belief(load_types())


def _lab(gd, executor=None, **kw):
    from bloonsim.fork.pool import InProcessExecutor
    from bloonsim.lab.offence import OffenceLab
    from bloonsim.lab.scheduler import LabScheduler
    from bloonsim.lab.store import TableStore

    store = TableStore()
    sch = LabScheduler(executor if executor is not None else InProcessExecutor(strict=False), store)
    return OffenceLab(gd, store, sch, belief_fn=kw.pop("belief_fn", _belief), **kw), store, sch


def _no_boost():
    from bloonsim.rush.lattice import PowerAvail

    return PowerAvail(None)


def _yellow_dump(tier="L0"):
    def pick(s):
        return (s.bloon == "Yellow" and s.regrow and not s.camo and s.fraction == 1.0 and s.spacing == "allout"
                and s.boost == "none" and not s.bait and s.funding_tier == tier)
    return pick


def _refresh(lab, sch, state, only, **kw):
    out = lab.refresh(state, 0, int(state.tick), None, powers=_no_boost(), his_boost_ready=False, only=only, **kw)
    n = 0
    while sch.queued() or sch.stats()["running"]:
        sch.run_once()
        n += 1
        assert n < 50
    return out


def _brief(row):
    """A compact view of a row for assertion messages."""
    return {"p_kill": row["p_kill"], "worst": row["p_kill_worst"], "e_lost": row["e_his_lives_lost"],
            "hold": dict(row["hold"]), "notes": list(row["notes"]), "conf": dict(row["confidence"]),
            "branches": [(b["key"], b["his_lives_lost"], b["excess"], b["p_kill"], b["truncated"], b["error"])
                         for b in row["branches"]]}


def _rush_rows(store):
    return [r for r in store.latest().rush if r["kind"] == "rush"]


# ------------------------------------------------------------------------------------------------------------------
# (a) / (b): the regrow-Yellow dump against an empty and a strong defence; (d) determinism; (f) the JSON round trip
# ------------------------------------------------------------------------------------------------------------------

_ROWS: dict[tuple, object] = {}


def _calib(which):
    from bloonsim.search.calibration import Calibration

    return Calibration(None) if which == "identity" else Calibration.load()


def _dump_row(gd, name, calib="packaged"):
    """The full-cash regrow-Yellow dump's row on board ``name`` (``calib``: "packaged" = the shipped
    ``calibration.json``, "identity" = real death iff the fork's excess >= 0)."""
    k = (name, calib)
    if k not in _ROWS:
        lab, store, sch = _lab(gd, calibration=_calib(calib))
        st = board(gd, name)
        out = _refresh(lab, sch, st, _yellow_dump())
        assert out["specs"] >= 1, out
        rows = _rush_rows(store)
        assert len(rows) == out["specs"] and sch.stats()["errors"] == 0, sch.stats()
        _ROWS[k] = (max(rows, key=lambda r: r["cost"]), store, lab)
    return _ROWS[k]


def _check_mapping(row, lab, gd, state):
    """Every branch's P(kill) is the calibration's cell at its excess (``search.evaluate.kill_probs``'s call)."""
    from bloonsim.lab.common import strongest_defence_type

    dfam = strongest_defence_type(state, 1, gd)
    for b in row["branches"]:
        if b["error"]:
            continue
        want = lab.calibration.p_kill(13, b["excess"], his_lives=LIVES, family="YP", defender_family=dfam)
        assert b["p_kill"] == pytest.approx(want, abs=1e-6), (b["key"], b["excess"])


def test_full_cash_regrow_yellow_kills_an_empty_defence(gd):
    row, _store, lab = _dump_row(gd, "weak", "identity")
    assert CASH - 100.0 <= row["cost"] <= CASH and row["funding_tier"] == "L0" and row["sells"] == ()
    br = row["branches"]
    keys = [b["key"] for b in br]
    assert "instant" in keys and "none" in keys and sum(k.startswith("type:") for k in keys) >= 3
    assert all(not b["error"] for b in br), [b["error"] for b in br]
    assert row["confidence"]["forks"] == len(br) and row["confidence"]["truncated"] == 0
    # identity calibration: every branch kills, the instant responder included
    assert row["p_kill_worst"] > 0.5, str(_brief(row))
    assert row["p_kill"] >= row["p_kill_worst"]
    assert row["e_his_lives_lost"] >= 0.9 * LIVES, str(_brief(row))
    assert row["e_his_lives_lost"] <= LIVES and row["his_lives"] == LIVES
    assert row["hold"]["known"] and row["hold"]["his_lives_lost"] < LIVES
    assert row["first_leak_tick"] is not None and row["first_leak_tick"] > row["base_tick"]
    assert row["rank"] > 0.5 * LIVES
    inst = next(b for b in br if b["key"] == "instant")
    assert inst["latency"] == 0 and inst["weight"] == pytest.approx(0.1)
    assert sum(b["weight_norm"] for b in br) == pytest.approx(1.0)
    _check_mapping(row, lab, gd, board(gd, "weak"))


def test_packaged_calibration_maps_the_same_forks(gd):
    """The shipped kill table on the same forks: per branch its band cell, the rush-level ``kill_all`` cell when
    every weighted branch kills (r11-15: at most 0.3125 per branch, 0.4795 for kill_all)."""
    ident, _s, _l = _dump_row(gd, "weak", "identity")
    row, _store, lab = _dump_row(gd, "weak")
    assert [(b["key"], b["excess"]) for b in row["branches"]] == [(b["key"], b["excess"]) for b in ident["branches"]]
    _check_mapping(row, lab, gd, board(gd, "weak"))
    mins = min(b["excess"] for b in row["branches"] if b["weight"] > 0)
    assert mins >= 0, str(_brief(row))
    from bloonsim.lab.common import strongest_defence_type

    pa = lab.calibration.p_kill_all(13, mins, strongest_defence_type(board(gd, "weak"), 1, gd))
    assert pa is not None and row["p_kill"] == pytest.approx(pa) and row["p_kill_worst"] == pytest.approx(pa)
    assert row["e_his_lives_lost"] == ident["e_his_lives_lost"] and row["rank"] < ident["rank"]
    warnings.warn(f"packaged calibration, r13 weak board, the $4,050 regrow-Yellow dump: p_kill {row['p_kill']} "
                  f"(kill_all at min excess {mins}), per-branch cells "
                  f"{sorted({b['p_kill'] for b in row['branches']})}")


def test_full_cash_regrow_yellow_does_not_kill_a_strong_defence(gd):
    row, _store, lab = _dump_row(gd, "strong", "identity")
    weak, _s, _l = _dump_row(gd, "weak", "identity")
    assert row["key"] == weak["key"]  # the same rush (our side is the same on both boards)
    assert row["p_kill"] < 0.1, str(_brief(row))
    assert row["e_his_lives_lost"] < weak["e_his_lives_lost"]
    assert row["rank"] < weak["rank"]
    assert all(b["excess"] < 0 for b in row["branches"] if b["key"] != "none"), str(_brief(row))
    _check_mapping(row, lab, gd, board(gd, "strong"))
    pk, _st, plab = _dump_row(gd, "strong")
    _check_mapping(pk, plab, gd, board(gd, "strong"))
    assert pk["p_kill"] < weak["p_kill"]


def test_determinism_two_refreshes_give_identical_rows(gd):
    row, _store, _l = _dump_row(gd, "weak")
    lab2, store2, sch2 = _lab(gd)
    _refresh(lab2, sch2, board(gd, "weak"), _yellow_dump())
    again = store2.latest().row("rush", row["key"])
    assert again is not None
    assert again.to_dict() == dict(row.to_dict())


def test_rows_round_trip_through_the_store_json(gd):
    from bloonsim.lab.offence import rows_for_core
    from bloonsim.lab.store import TableSet

    row, store, _l = _dump_row(gd, "weak")
    s = store.latest()
    back = TableSet.from_json(s.to_json())
    assert back.row("rush", row["key"]).to_dict() == row.to_dict()
    assert json.loads(s.to_json())["rush"][0]["kind"] == "rush"
    core = rows_for_core(store, now_tick=int(row["base_tick"]) + 10)
    assert [r["key"] for r in core] == [row["key"]]
    assert rows_for_core(store, now_tick=int(row["base_tick"]) + 601) == []
    assert rows_for_core(store, min_confidence_forks=99) == []


# ------------------------------------------------------------------------------------------------------------------
# (c) pricing: an L1 row sells farms and costs more forward economy than the L0 row
# ------------------------------------------------------------------------------------------------------------------

def test_eco_delta_of_an_l1_row_is_below_the_l0_rows(gd):
    from bloonsim.economy.eco_table import eco_delta, eco_row
    from bloonsim.rush.enumerate import enumerate_rushes

    lab, _store, _sch = _lab(gd)
    st = board(gd, "weak")
    base = lab._base(st, 0, int(st.tick), None)
    tiers = base.funding.tiers
    assert tiers.L1 is not None and tiers.L1 > tiers.L0 == CASH
    specs = enumerate_rushes(st, 0, gd, tiers, powers=_no_boost(), his_boost_ready=False)
    l0 = max((s for s in specs if _yellow_dump("L0")(s)), key=lambda s: s.cost)
    l1 = max((s for s in specs if _yellow_dump("L1")(s)), key=lambda s: s.cost)
    assert l1.cost > CASH >= l0.cost
    r0 = lab.row_from(base, l0, [], []).to_row()
    r1 = lab.row_from(base, l1, [], []).to_row()
    assert r0["sells"] == [] and r1["sells"], r1["sells"]
    farm_ids = {f.tower_id for f in base.eco.farms}
    assert set(r1["sells"]) <= farm_ids
    assert r1["eco_delta"] < r0["eco_delta"] < 0
    ours = eco_row(st, 0, gd)
    assert r1["eco_delta"] == pytest.approx(eco_delta(ours, spend=l1.cost, sells=r1["sells"]), abs=1e-3)
    # selling the farms costs more than their sell value: the gap exceeds the extra spend alone
    assert r0["eco_delta"] - r1["eco_delta"] > (l1.cost - l0.cost) - sum(
        f.sell_value for f in ours.farms if f.tower_id in r1["sells"]) + 1e-6
    # the shortest prefix: one sale fewer would not cover the price
    proceeds = {t: v for t, v, _b in base.funding.orders["L1"]}
    assert CASH + sum(proceeds[t] for t in r1["sells"][:-1]) < l1.cost


# ------------------------------------------------------------------------------------------------------------------
# (e) scheduling: a changed board marks the computed rows dirty and they are recomputed first
# ------------------------------------------------------------------------------------------------------------------

def _yellow_any_l0(s):
    return s.bloon == "Yellow" and s.regrow and not s.camo and s.funding_tier == "L0" and s.spacing == "allout" \
        and s.boost == "none" and not s.bait


def test_changed_board_marks_rows_dirty_and_recomputes_them_first(gd):
    from bloonsim.lab.offence import HOLD_KEY
    from bloonsim.lab.scheduler import TIER_DIRTY, TIER_NEW
    from bloonsim.lab.store import freeze

    light = dict(latency_draws=((0.5, 1.0),), include_instant_responder=False, include_no_reaction=False)
    lab, store, sch = _lab(gd, **light)
    weak = board(gd, "weak")
    _refresh(lab, sch, weak, _yellow_dump())
    first = {r["key"]: r for r in _rush_rows(store)}
    assert len(first) == 1
    # his board changed (his cash: what his policies spend), and a wider set of specs (the fractions are new rows)
    strong = board(gd, "weak")
    strong.players[1].cash = float(strong.players[1].cash) + 2000.0
    out = lab.refresh(strong, 0, int(strong.tick), None, powers=_no_boost(), his_boost_ready=False,
                      only=_yellow_any_l0)
    assert out["dirty"] == 1 and out["specs"] > 1
    q = [(k, p) for t, k, p in sch.queued() if k != HOLD_KEY]
    assert q[0][0] in first and q[0][1] >= TIER_DIRTY
    assert all(TIER_NEW <= p < TIER_DIRTY for _k, p in q[1:])
    # the full-count dump is the dominant one among the new rows: the fractions queue after it
    new = [k for k, _p in q[1:]]
    assert len(new) == out["specs"] - 1
    sch.run_once(max_jobs=2)  # the hold of the new base, then the dirty row
    again = store.latest().row("rush", q[0][0])
    assert again["deps_signature"] != first[q[0][0]]["deps_signature"]
    assert again["deps_signature"][0] == freeze(lab.base.his_sig)
    assert sch.stats()["errors"] == 0
    assert all(store.latest().row("rush", k) is None for k in new)
    # specs no longer enumerated are dropped
    lab.refresh(strong, 0, int(strong.tick), None, powers=_no_boost(), his_boost_ready=False,
                only=lambda s: s.key == new[0])
    assert store.latest().row("rush", q[0][0]) is None
    assert [k for _t, k, _p in sch.queued() if k != HOLD_KEY] == [new[0]]


def test_priority_dominance_order(gd):
    from bloonsim.lab.offence import dominance

    lab, _store, sch = _lab(gd)
    st = board(gd, "weak")
    lab.refresh(st, 0, int(st.tick), None, powers=_no_boost(), his_boost_ready=False,
                only=lambda s: s.bloon == "Yellow" and s.regrow and not s.camo and s.funding_tier == "L0")
    q = [k for t, k, p in sch.queued() if k != "__hold__"]
    assert sch.queued()[0][1] == "__hold__"  # the hold reference first
    doms = [dominance(lab.specs[k]) for k in q]
    assert doms == sorted(doms, reverse=True) and doms[0] == 2 and 1 in doms and 0 in doms, doms


# ------------------------------------------------------------------------------------------------------------------
# (g) a truncated fork lowers the confidence and is reported per branch
# ------------------------------------------------------------------------------------------------------------------

def test_truncated_forks_lower_confidence(gd):
    from bloonsim.lab.offence import rows_for_core

    lab, store, sch = _lab(gd, latency_draws=((0.5, 1.0),), tick_cap=30)
    st = board(gd, "weak")
    _refresh(lab, sch, st, _yellow_dump())
    row = _rush_rows(store)[0]
    br = row["branches"]
    assert br and all(b["truncated"] for b in br if not b["error"]), br
    assert row["confidence"]["truncated"] == sum(1 for b in br if b["truncated"])
    assert row["confidence"]["forks"] == 0
    assert rows_for_core(store, now_tick=int(row["base_tick"])) == []


# ------------------------------------------------------------------------------------------------------------------
# the refresh time: every enumerated row of the weak board on a 2-worker pool
# ------------------------------------------------------------------------------------------------------------------

def test_full_refresh_two_workers_timing(gd):
    from bloonsim.fork.pool import ForkPool

    st = board(gd, "weak")
    with ForkPool(gd, 2) as pool:
        pool.warm(st)
        lab, store, sch = _lab(gd, executor=pool)
        t0 = time.perf_counter()
        out = lab.refresh(st, 0, int(st.tick), None)
        t_enum = time.perf_counter() - t0
        while sch.queued() or sch.stats()["running"]:
            sch.run_once()
            time.sleep(0.002)
            assert time.perf_counter() - t0 < 170.0, sch.stats()
        wall = time.perf_counter() - t0
        st_ = sch.stats()
        sch.close()
    rows = _rush_rows(store)
    assert len(rows) == out["specs"] and st_["errors"] == 0, st_
    forks = st_["forks_run"]
    msg = (f"OffenceLab full refresh (2 workers, synthetic r13 weak board): {len(rows)} rows, {forks} forks "
           f"({forks / max(1, len(rows)):.1f} per row), wall {wall:.1f} s (enumeration + submit {t_enum:.2f} s), "
           f"{st_['forks_per_s']} forks/s, row latency mean {st_['latency']['mean_ms']} ms p95 "
           f"{st_['latency']['p95_ms']} ms; rows with p_kill > 0.5: {sum(r['p_kill'] > 0.5 for r in rows)}")
    warnings.warn(msg)
