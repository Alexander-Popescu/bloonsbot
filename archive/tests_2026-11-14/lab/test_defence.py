"""The DefenceLab (``bloonsim/lab/defence.py``, T6) on planted boards (``match.scenario``):

* (a) volcano r20, two Bloonchipper 2-0 and a farm, his $5,000 (2 BFBs plausible): the pure hold dies to the BFB
  rush, the best ANSWER is a MOAB-path Chipper tier (3-0) that passes P1;
* (b) a sell-funded answer ranks below every cash-funded answer of equal survival on ``rank_eco``;
* (c) a Tower Boost row is priced (``eco_delta <= -power_price``) and ranks below the P1-passing cash answers;
* (d) the hold's natural death on a safe board is ~0 and the hold passes P1 when no THREAT row kills it;
* (e) two refreshes give the same tables; (f) the store's JSON round trip of both tables;
* (g) his defender types' policies in our-field forks: not supported (strict xfail, the reason in the docstring);
* the probability split (``size_cdf`` / ``partition``), ``rows_for_core``, the applied fork mode, and the measured
  r20 refresh on a 2-worker pool (the numbers go to the module docstring).
"""

from __future__ import annotations

import inspect
import time
import warnings

import pytest

from bloonsim.lab import answers as A
from bloonsim.lab import defence as D

pytestmark = pytest.mark.needs_game_data

US = ("BananaFarm", "Bloonchipper", "MonkeyAce")
POWERS = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")
_SPOTS: dict[tuple, tuple] = {}


def _state(gd, *, map_name="volcano", rnd=20, cash=(1500.0, 3000.0), income=(600.0, 600.0), lives=(150, 150),
           towers=((), ()), natural="from_round"):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(US), Loadout(US)), seed=1)
    ready = {p: 999.0 for p in POWERS}
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=tuple(PlayerSpec(cash=cash[s], income=income[s], lives=lives[s], towers=tuple(towers[s]),
                                           power_elapsed=dict(ready)) for s in (0, 1)),
                  natural_waves=natural)
    return build_state(sc, gd)


def _spots(gd, map_name, side, types):
    """Spots for ``types`` placed in order on ``side`` (farms at the farm spot, the rest at the pro spot, else the
    coverage spot), each with the earlier ones standing."""
    from bloonsim.maps_ai.placement import best_spot, farm_spot, pro_spot
    from bloonsim.match.scenario import TowerSpec

    key = (map_name, side, tuple(types))
    if key not in _SPOTS:
        placed: list = []
        for typ in types:
            tw = (tuple(placed), ()) if side == 0 else ((), tuple(placed))
            env = A._spot_env(_state(gd, map_name=map_name, towers=tw, natural="none"), side, gd, US)
            p = farm_spot(env, typ) if typ == "BananaFarm" else (pro_spot(env, typ) or best_spot(env, typ))
            assert p is not None, (map_name, side, typ)
            placed.append(TowerSpec(typ, float(p[0]), float(p[1])))
        _SPOTS[key] = tuple((s.x, s.y) for s in placed)
    return _SPOTS[key]


def _towers(gd, map_name, side, rows):
    from bloonsim.match.scenario import TowerSpec

    xy = _spots(gd, map_name, side, [t for t, _s in rows])
    return tuple(TowerSpec(t, x, y, upgrade_seq=tuple(seq)) for (t, seq), (x, y) in zip(rows, xy))


#: (a): the volcano board of the live session (Chipper 2-x, BFBs coming) with a second Chipper so that the bloon
#: rushes are held and the blimps are the threat
OURS_R20 = (("BananaFarm", (0, 0)), ("Bloonchipper", (0, 0)), ("Bloonchipper", (0, 0)))
HIS_R20 = (("BananaFarm", (0, 0)), ("Bloonchipper", (0, 0, 0, 1)), ("MonkeyAce", (0, 0, 1)))
#: (b)-(f): a safe early board (natural waves on, his cash small)
OURS_SAFE = (("BananaFarm", (0, 0)), ("Bloonchipper", (0, 0)), ("Bloonchipper", (0, 0)))
HIS_SAFE = (("BananaFarm", (0,)), ("Bloonchipper", (0,)))


def _board(gd, *, ours=OURS_R20, his=HIS_R20, map_name="volcano", rnd=20, **kw):
    t = (_towers(gd, map_name, 0, ours), _towers(gd, map_name, 1, his))
    return _state(gd, map_name=map_name, rnd=rnd, towers=t, **kw)


def _r20(gd):
    return _board(gd, cash=(4500.0, 5000.0), natural="none")


def _safe(gd):
    return _board(gd, ours=OURS_SAFE, his=HIS_SAFE, rnd=8, cash=(600.0, 400.0), income=(300.0, 250.0))


def _lab(gd, executor=None, **kw):
    from bloonsim.fork.pool import InProcessExecutor
    from bloonsim.lab.scheduler import LabScheduler
    from bloonsim.lab.store import TableStore

    store = TableStore()
    sch = LabScheduler(executor if executor is not None else InProcessExecutor(), store)
    return D.DefenceLab(gd, store, sch, **kw), store, sch


def _run(lab, sch, ms, **kw):
    sch.set_tick(int(ms.tick))
    info = lab.refresh(ms, 0, int(ms.tick), loadout=US, **kw)
    out = lab.run_until_idle(timeout_s=170.0)
    return info, out


def _identity():
    from bloonsim.search.calibration import Calibration

    return Calibration(None)


_SAFE_RUN: dict = {}


def _safe_run(gd):
    """The safe board's tables (computed once for (b)-(d) and (f))."""
    if not _SAFE_RUN:
        from bloonsim.opponent.belief import Belief
        from bloonsim.opponent.types import load_types

        ms = _safe(gd)
        belief = Belief(load_types())
        lab, store, sch = _lab(gd, max_answers=60, max_threats=6, horizons=("now", "+1"), belief_fn=lambda: belief)
        info, out = _run(lab, sch, ms)
        _SAFE_RUN.update(ms=ms, lab=lab, store=store, sch=sch, info=info, out=out)
    return _SAFE_RUN


# ------------------------------------------------------------------------------------------------------------------
# pure parts
# ------------------------------------------------------------------------------------------------------------------

def test_size_cdf_and_partition():
    from types import SimpleNamespace as NS

    F = D.size_cdf({"size_over_income": {"p25": 1.0, "p50": 2.0, "p75": 4.0, "p90": 8.0}})
    xs = [0.0, 0.5, 1.0, 2.0, 3.0, 4.0, 8.0, 10.0, 20.0, 1e9]
    ys = [F(x) for x in xs]
    assert ys == sorted(ys) and ys[0] == 0.0 and ys[-1] == 1.0
    assert F(1.0) == pytest.approx(0.25) and F(4.0) == pytest.approx(0.75) and F(8.0) == pytest.approx(0.9)
    assert D.size_cdf({})(5.0) == 0.0

    def cand(key, cost):
        return D._Cand(plan=NS(key=key, cost=cost), source="x", family="Blimp", horizon="now", offset=0)

    rows = [cand("small", 300.0), cand("base", 600.0), cand("mid", 1800.0), cand("dump", 3000.0)]
    inc = 300.0  # x = 1, 2, 6, 10
    m = D.partition(rows, 0.2, F, inc, "base")
    assert m["small"] == 0.0  # below the plausible row: its mass is the base row's (as today's P1)
    assert sum(m.values()) == pytest.approx(0.2)
    assert m["dump"] == pytest.approx(0.2 * (1.0 - F(10.0)))  # the all-in share
    assert m["base"] == pytest.approx(0.2 * F(6.0))
    # no plausible row: the sizes below the smallest row stay in p_none
    m2 = D.partition(rows[2:], 0.1, F, inc, None)
    assert sum(m2.values()) == pytest.approx(0.1 * (1.0 - F(6.0)))
    # no income: the largest row takes the mass
    m3 = D.partition(rows, 0.1, F, 0.0, None)
    assert m3["dump"] == pytest.approx(0.1) and sum(m3.values()) == pytest.approx(0.1)


def test_p_death_of_matches_the_evaluator():
    from bloonsim.search.calibration import Calibration
    from bloonsim.search.evaluate import lives_floor

    cal = Calibration.load()
    need = max(1, 150 - lives_floor(150) + 1)
    assert D.lives_need(150) == need == 121
    for f in (0, 5, 40, 90, 150):
        assert D.p_death_of(cal, 20, None, f, need) == pytest.approx(cal.p_real_ge("survive", 20, None, f, need))
    assert D.p_death_of(cal, 20, None, None, need) == 1.0
    iv = D.lives_interval(cal, 20, "natural", 10)
    assert iv["fork"] == 10 and iv["lo"] <= iv["p50"] <= iv["hi"]


# ------------------------------------------------------------------------------------------------------------------
# (a) volcano r20: the blimp threat and the MOAB-path answer
# ------------------------------------------------------------------------------------------------------------------

def test_volcano_r20_blimp_answer(gd):
    """His $5,000 makes 2 BFBs his plausible Blimp rush (p 0.14 at the r16-20 cell). The pure hold (``self_policy``
    off: the row is what doing nothing does; with the self policy on, the reaction buys the MOAB tier itself and the
    hold holds) dies to it; the best answer by ``rank_survive_rush`` buys the Chipper's MOAB tier (path 1 tier 3,
    Super Wide Funnel) and passes P1. Raw fork readings (the identity calibration): the packaged survive table reads a
    dead fork at 150 lives as P(death) 0.15 (pooled rush row, r16-20), so "> 0.5" is a statement about the forks."""
    ms = _r20(gd)
    chips = {int(t) for t, v in ms.sides[0].towers.items() if v.type_name == "Bloonchipper"}
    lab, store, sch = _lab(gd, max_answers=40, max_threats=6, horizons=("now",), calibration=_identity(),
                           self_policy=False)
    info, out = _run(lab, sch, ms)
    assert out["done"] and sch.stats()["errors"] == 0, (out, sch.stats())
    snap = store.latest()
    blimp = [r for r in snap.threat if r["family"] == "Blimp" and r["p"] > 0.0]
    assert blimp, [(r["key"], r["p"]) for r in snap.threat]
    worst = max(blimp, key=lambda r: r["p"])
    assert "BFB" in worst["plan"]["key"] and worst["moab"]
    assert worst["p_death_hold"] > 0.5 and worst["lives_lost_hold"]["fork"] >= D.lives_need(150), worst
    hold = snap.row("answer", "hold")
    assert hold is not None and not hold["passes_p1"]
    best = min(snap.answer, key=lambda r: r["rank_survive_rush"])
    assert best["rank_survive_rush"] == 1 and best["rank"] == -1
    tiers = {(int(t), int(p), int(k)) for t, p, k in best["spec"]["upgraded"]}
    assert any(t in chips and p == 0 and k >= 3 for t, p, k in tiers), (best["key"], tiers)
    assert best["p_death_expected"] < lab.p_floor and best["passes_p1"]
    assert best["per_threat"][worst["key"]]["lives_lost"] < worst["lives_lost_hold"]["fork"]
    # the THREAT row names an answer at least as good as the best (the lowest P(death) read against it)
    assert worst["p_death_best"] <= best["per_threat"][worst["key"]]["p_death"] + 1e-12
    assert snap.row("answer", worst["best_answer_key"]) is not None
    # MOAB-class rows are kept whenever legal (the dump and template blimps at p 0 too)
    assert sum(1 for r in snap.threat if r["moab"]) >= 2
    # the ranks are positions over every row; the default sort follows rank_survive_rush
    assert sorted(r["rank_survive_rush"] for r in snap.answer) == list(range(1, len(snap.answer) + 1))
    assert [r["key"] for r in snap.ranked("answer")] == [r["key"] for r in sorted(snap.answer,
                                                                                   key=lambda r: r["rank_survive_rush"])]


# ------------------------------------------------------------------------------------------------------------------
# (b) (c) (d) on the safe board
# ------------------------------------------------------------------------------------------------------------------

def test_hold_safe_board_passes_p1(gd):
    run = _safe_run(gd)
    snap = run["store"].latest()
    hold = snap.row("answer", "hold")
    assert hold is not None and run["out"]["done"], run["out"]
    assert hold["p_death_natural"] < 0.005, hold["p_death_natural"]
    assert hold["natural_lives_lost"]["fork"] is not None
    killers = [r for r in snap.threat if r["p"] > 0 and (r["p_death_hold"] or 0.0) > run["lab"].p_floor]
    if not killers:
        assert hold["passes_p1"] and hold["p_death_expected"] <= run["lab"].p_floor, hold["p_death_by_horizon"]
    assert hold["eco_delta"] == 0.0 and hold["cost"] == 0.0
    assert hold["confidence"]["forks"] == len(snap.threat) + 1 == hold["confidence"]["own_forks"]
    for r in snap.threat:  # every THREAT row read by the hold
        assert r["p_death_hold"] is not None and r["confidence"]["forks"] == 1


def test_sell_funded_ranks_below_cash_funded_on_eco(gd):
    run = _safe_run(gd)
    snap = run["store"].latest()
    ms = run["ms"]
    eco = {int(t) for t, v in ms.sides[0].towers.items() if v.type_name == "BananaFarm"}
    sold_eco = [r for r in snap.answer if r["answer_kind"] == "sell_fund" and r["sells"]
                and all(int(t) in eco for t, _v in r["sells"]) and r["eco_delta"] is not None]
    cash = [r for r in snap.answer if not r["sells"] and r["power"] is None and r["eco_delta"] is not None]
    assert sold_eco and cash, [r["key"] for r in snap.answer]
    pairs = 0
    for s in sold_eco:
        assert s["eco_delta"] < -s["cost"]  # the farm's forward economy is lost too, not only its resale
        for c in cash:
            if abs(c["p_death_expected"] - s["p_death_expected"]) <= 1e-12:
                assert c["rank_eco"] < s["rank_eco"], (c["key"], s["key"])
                pairs += 1
    assert pairs > 0


def test_tower_boost_priced_and_ranked_below_cash_answers(gd):
    for snap in (_safe_run(gd)["store"].latest(),):
        tb = [r for r in snap.answer if r["power"] == "TowerPower_Boost" and r["answer_kind"] == "power"]
        assert tb, sorted(r["key"] for r in snap.answer)
        for r in tb:
            assert r["power_price"] > 0.0 and r["cost"] == 0.0
            assert r["eco_delta"] <= -r["power_price"] + 1e-9  # never free
            assert r["priced_cost"] == pytest.approx(r["power_price"])
            passing_cash = [c for c in snap.answer if c["passes_p1"] and c["power"] is None]
            if passing_cash:  # the cash answers pass: the power is a lower-ranked row
                assert r["rank_eco"] > min(c["rank_eco"] for c in passing_cash)
                assert r["rank_eco"] > snap.row("answer", "hold")["rank_eco"]
            else:  # it appears as the answer only when the cash answers fail P1
                assert r["passes_p1"]


# ------------------------------------------------------------------------------------------------------------------
# (e) (f) determinism and the record
# ------------------------------------------------------------------------------------------------------------------

def _tables(store):
    snap = store.latest()
    return {t: sorted((r.to_dict() for r in snap.rows(t)), key=lambda d: d["key"]) for t in ("threat", "answer")}


def test_two_refreshes_are_deterministic(gd):
    ms = _safe(gd)
    a, sa, cha = _lab(gd, max_answers=16, max_threats=4, horizons=("now",))
    b, sb, chb = _lab(gd, max_answers=16, max_threats=4, horizons=("now",))
    _run(a, cha, ms)
    _run(b, chb, _safe(gd))
    ta, tb = _tables(sa), _tables(sb)
    assert ta == tb
    assert ta["answer"] and ta["threat"]
    # the same lab refreshed again on the same root: the same rows
    _run(a, cha, ms)
    assert _tables(sa) == ta


def test_store_json_round_trip(gd):
    from bloonsim.lab.store import TableSet

    snap = _safe_run(gd)["store"].latest()
    back = TableSet.from_json(snap.to_json())
    assert back.to_dict() == snap.to_dict()
    assert len(back.threat) == len(snap.threat) and len(back.answer) == len(snap.answer)
    h = back.row("answer", "hold")
    assert h is not None and h["spec"]["kind"] == "hold" and A.AnswerSpec.from_dict(h["spec"].to_dict()) == A.HOLD
    for r in back.answer:  # every row's spec reads back as an AnswerSpec
        A.AnswerSpec.from_dict(r["spec"].to_dict())
    assert back.meta["defence"]["his_policy"] == D.HIS_POLICY


# ------------------------------------------------------------------------------------------------------------------
# (g) his side in our forks
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="his defender types' policies are not run in forks on OUR field: "
                                       "VulnForker.run_plan has one policy slot (the forker side's: ours); his rush "
                                       "and his Bloon Boost tick are played, his own reactions (Tower Boost, "
                                       "purchases) act on his field only and are not modelled (defence.HIS_POLICY)")
def test_his_tower_boost_changes_our_lives(gd):
    from bloonsim.fork.vulnfinder import VulnForker

    params = inspect.signature(VulnForker.run_plan).parameters
    assert "his_policy" in params or "attacker_policy" in params


def test_rows_record_the_his_policy_status(gd):
    snap = _safe_run(gd)["store"].latest()
    assert snap.threat
    for r in snap.threat:
        assert r["his_policy"] == D.HIS_POLICY and "not modelled" in r["his_policy"]
        assert isinstance(r["his_type"], str) and r["his_type"]  # the belief's top type, for the record


# ------------------------------------------------------------------------------------------------------------------
# the core's read, the applied mode
# ------------------------------------------------------------------------------------------------------------------

def test_rows_for_core_filters_and_orders(gd):
    run = _safe_run(gd)
    store = run["store"]
    th, an = D.rows_for_core(store)
    snap = store.latest()
    assert len(an) == len(snap.answer) and len(th) == len(snap.threat)
    assert [r["rank_survive_rush"] for r in an] == sorted(r["rank_survive_rush"] for r in an)
    ranks = [r["rank"] for r in th]
    assert ranks == sorted(ranks, reverse=True)
    t0 = int(run["ms"].tick)
    assert D.rows_for_core(store, now_tick=t0 + 601) == ((), ())
    assert D.rows_for_core(store, min_confidence_forks=10 ** 6)[1] == ()


def test_applied_mode_runs(gd):
    ms = _r20(gd)
    lab, store, sch = _lab(gd, max_answers=6, max_threats=3, horizons=("now",), fork_mode="applied",
                           self_policy=False)
    _info, out = _run(lab, sch, ms)
    snap = store.latest()
    assert out["done"] and sch.stats()["errors"] == 0
    assert snap.row("answer", "hold") is not None and len(snap.answer) == 6
    assert all(r["confidence"]["forks"] >= 1 or r["refused"] or r["shared_with"] for r in snap.answer)


# ------------------------------------------------------------------------------------------------------------------
# measured: the r20 refresh on 2 workers
# ------------------------------------------------------------------------------------------------------------------

def test_r20_refresh_two_workers(gd):
    """The full defaults (3 horizons, 12 threats, 300 answers, self policy on, the packaged calibration) on the r20
    board, 2 pool workers: every answer lands, no errors; the numbers go to the module docstring."""
    from bloonsim.fork.pool import ForkPool

    ms = _r20(gd)
    with ForkPool(gd, 2) as pool:
        pool.warm(ms)
        lab, store, sch = _lab(gd, executor=pool)
        t0 = time.perf_counter()
        info, out = _run(lab, sch, ms)
        wall = time.perf_counter() - t0
        st = sch.stats()
        ps = pool.stats
        sch.close()
    snap = store.latest()
    assert out["done"] and st["errors"] == 0, (out, st)
    assert len(snap.answer) == info["answers"] and snap.row("answer", "hold") is not None
    msg = (f"defence r20 refresh (2 workers): {wall:.1f} s wall, hold {out['hold_s']} s, enumerate "
           f"{info['enumerate_s']} s; THREAT {len(snap.threat)} rows, ANSWER {len(snap.answer)} rows, forks "
           f"{out['forks']} ({st['forks_per_s']} forks/s, mean fork {1000 * ps.lane_fork_s['lab'] / max(1, ps.lane_done['lab']):.1f} ms), "
           f"inherited {sum(r['confidence']['inherited'] for r in snap.answer)}, "
           f"P1-passing {sum(1 for r in snap.answer if r['passes_p1'])}, policy: {info['policy']}")
    warnings.warn(msg)
