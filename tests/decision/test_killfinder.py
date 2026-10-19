"""Kill finder (decision/killfinder.py) and rush lattice (decision/rushes.py) on fixed meta boards.

Boards: the meta strategy against itself on two maps, snapshotted when the calendar reaches rounds 8, 13 and 22
(the full-tick C++ engine builds them in ~10 s per map). The attacker is player 0, the defender player 1.

* a board where a rush we can afford kills (the real board with the attacker's cash raised): the finder finds a
  robust kill, and an exhaustive run over the same small lattice (no pruning, no early exit) confirms it is a
  robust kill and that one exists;
* a board that holds everything affordable (the real cash at round 22): the exhaustive run finds no kill and the
  finder reports none;
* every fork is native (no ``NativeRequired``: no "error" verdict, no Python fallback tick), results are
  deterministic, and the timing test reports forks/s and plans/s.
"""

from __future__ import annotations

import time

import pytest

from bloonsim.decision.killfinder import KillBudget, find_kill, finder_stats
from bloonsim.decision.rushes import enumerate_sends, lattice_for_state

pytestmark = pytest.mark.needs_game_data

MAPS = ("park", "offside")
ROUNDS = (8, 13, 22)
_BOARDS: dict[str, dict[int, object]] = {}


def boards(gd, map_name: str) -> dict[int, object]:
    """{round: MatchState} of a meta-vs-meta match on ``map_name`` (built once per map)."""
    if map_name not in _BOARDS:
        from bloonsim.decision.arena import loadout_towers, make_player
        from bloonsim.match.config import Loadout, MatchConfig
        from bloonsim.match.match import Match
        from bloonsim.match.runner import PlayerSlot, drive, start_players
        from bloonsim.match.snapshot import clone_state

        ps = [make_player("meta", gd), make_player("meta", gd)]
        cfg = MatchConfig(map_name=map_name, seed=1, core="cpp_full",
                          loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
        m = Match.new(cfg, gd)
        slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
        start_players(m, slots)
        snaps: dict[int, object] = {}
        while m.result is None and len(snaps) < len(ROUNDS):
            drive(m, slots, 60)
            for r in ROUNDS:
                if r not in snaps and m.state.round.current >= r:
                    snaps[r] = clone_state(m.state, drop_events=True)
        assert len(snaps) == len(ROUNDS), f"{map_name}: the match ended before round {max(ROUNDS)}"
        _BOARDS[map_name] = snaps
    return _BOARDS[map_name]


def _lattice(gd, ms, cash=None, plans=16):
    lat = lattice_for_state(ms, 0, gd, cash=cash, max_variants=4, max_pairs=2)
    return lat, lat.plans(plans)


EXHAUSTIVE = KillBudget(max_forks=10 ** 6, refine_forks=0, stop_at_first_robust=False, prune_margin=None,
                        cost_prune=False, report_reactions=False, baseline=False)


def _robust_kills(res):
    return {v.plan.key: v for v in res.evaluated if v.kill and v.robust}


def _assert_native(res):
    errors = [(v.plan.key, v.note) for v in res.evaluated if v.verdict == "error"]
    assert not errors, errors


# ------------------------------------------------------------------------------------------------------------------
# the lattice
# ------------------------------------------------------------------------------------------------------------------

def test_lattice_bounded_ordered_and_exact(gd):
    from bloonsim.analysis.sends import catalogue, plan_dispatch, sender_view

    ms = boards(gd, "park")[13]
    view = sender_view(ms, 0, gd, cash=2000.0)
    cat = catalogue(ms, 0, gd)
    plans = enumerate_sends(13, 2000.0, view, cat, None, "allout,spaced:2,delay:3", 500)
    assert plans and len(plans) <= 500
    assert len({p.key for p in plans}) == len(plans)
    assert [p.level for p in plans] == sorted(p.level for p in plans)  # coarse to fine
    assert all(p.boost == "none" for p in plans)  # no powers given: no boost plans
    rnd = int(ms.sides[0].round.round)
    by_key = {v.key: v for v in cat}
    assert all(by_key[k].unlock_round <= 13 for p in plans for k, _ in p.composition)
    avail = 2000.0 + 2 * ms.players[0].income  # the cash bound: at most a couple of payouts inside 2 s
    assert all(p.cost <= avail for p in plans)
    # all-out homogeneous plans: the purchase ticks of analysis.sends.plan_dispatch (the exact dispatch model)
    n = 0
    for p in plans:
        if p.spacing == "allout" and len(p.composition) == 1:
            v = by_key[p.composition[0][0]]
            ref = plan_dispatch(view, [v] * p.composition[0][1], horizon_tick=view.tick + 180 * 60)
            assert ref.complete and ref.purchase_ticks == p.purchase_ticks, p.key
            n += 1
    assert n >= 3
    # spaced plans keep the gap, delayed plans start late
    for p in plans:
        if p.spacing.startswith("spaced:"):
            assert all(b - a >= 120 for a, b in zip(p.purchase_ticks, p.purchase_ticks[1:])), p.key
        if p.spacing.startswith("delay:"):
            assert p.purchase_ticks[0] >= view.tick + 180, p.key
    # the calendar gate: at an earlier round only the bloonsets unlocked by then are used
    early = enumerate_sends(rnd - 6, 2000.0, view, cat, None, "allout", 500)
    used_early = {k for p in early for k, _ in p.composition}
    assert used_early and all(by_key[k].unlock_round <= rnd - 6 for k in used_early)
    assert any(by_key[k].unlock_round > rnd - 6 for p in plans for k, _ in p.composition)


def test_lattice_boost_modes_and_siblings(gd):
    from bloonsim.decision.rushes import PowerAvail

    ms = boards(gd, "park")[13]
    lat = lattice_for_state(ms, 0, gd, cash=3000.0, powers=PowerAvail(0.0))
    plans = lat.plans(400)
    modes = {p.boost for p in plans}
    assert {"none", "first"} <= modes
    for p in plans:
        if p.boost == "first":
            assert p.boost_tick == p.purchase_ticks[0]
        if p.boost == "mid":
            assert p.boost_tick == p.purchase_ticks[len(p.sends) // 2] and p.boost_tick > p.purchase_ticks[0]
    late = lattice_for_state(ms, 0, gd, cash=3000.0, powers=PowerAvail(10_000.0)).plans(400)
    assert all(p.boost == "none" for p in late)  # boost not ready during any purchase
    top = plans[0]
    sib = lat.siblings(top)
    assert sib and all(s.cost < top.cost and s.family == top.family for s in sib)
    assert [s.cost for s in sib] == sorted(s.cost for s in sib)


# ------------------------------------------------------------------------------------------------------------------
# the finder
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("map_name", MAPS)
def test_finds_known_lethal_rush(gd, map_name):
    """Raised cash at rounds 13 and 22: a robust kill exists (exhaustive over the small lattice) and the finder,
    with its pruning and early exit, finds one that the exhaustive run confirms."""
    found = 0
    for rnd in (13, 22):
        ms = boards(gd, map_name)[rnd]
        lat, plans = _lattice(gd, ms, cash=4000.0)
        ex = find_kill(ms, 1, plans, EXHAUSTIVE, gd=gd, attacker_cash=4000.0)
        _assert_native(ex)
        kills = _robust_kills(ex)
        res = find_kill(ms, 1, plans, KillBudget(max_forks=10 ** 6), gd=gd, attacker_cash=4000.0,
                        expand=lat.siblings)
        _assert_native(res)
        if not kills:
            assert res.verdict != "kill"
            continue
        found += 1
        assert res.verdict == "kill" and res.best is not None, (rnd, sorted(kills))
        assert res.best.robust and res.best.reactions.get("all") == "kill"
        # the choice is a robust kill on an independent check (its refinement may pick a cheaper sibling that is
        # not in the lattice), and the refinement never makes it dearer than the first robust kill in prior order
        confirm = find_kill(ms, 1, [res.best.plan], EXHAUSTIVE, gd=gd, attacker_cash=4000.0)
        assert _robust_kills(confirm), res.best.plan.key
        first = next(v for v in ex.evaluated if v.kill and v.robust)
        assert res.best.plan.cost <= first.plan.cost
        print(f"{map_name} r{rnd}: finder {res.best.plan.key} ${res.best.cost:.0f} ({res.forks} forks); "
              f"lattice: {len(kills)} robust kills of {len(plans)}, cheapest "
              f"${min(v.plan.cost for v in kills.values()):.0f} ({ex.forks} forks)")
        # pruning and the early exit save forks (against the exhaustive run with the same baseline and reaction
        # reports: the frozen defender cap turns late kills into unresolved plans whose single reactions are run)
        from dataclasses import replace

        ex2 = find_kill(ms, 1, plans, replace(EXHAUSTIVE, baseline=True, report_reactions=True), gd=gd,
                        attacker_cash=4000.0)
        assert res.forks < ex2.forks, (res.forks, ex2.forks)
    assert found >= 1, f"{map_name}: no robust kill with 4000 $ at rounds 13/22"


@pytest.mark.parametrize("map_name", MAPS)
def test_real_cash_agrees_with_exhaustive(gd, map_name):
    """The attacker's real cash at rounds 8, 13, 22: the finder reports a kill exactly when the exhaustive run
    over the small lattice finds a robust one, and none when the board holds every plan (at least one board per
    map holds)."""
    held = 0
    for rnd in ROUNDS:
        ms = boards(gd, map_name)[rnd]
        lat, plans = _lattice(gd, ms)
        if not plans:
            held += 1
            continue
        ex = find_kill(ms, 1, plans, EXHAUSTIVE, gd=gd)
        _assert_native(ex)
        kills = _robust_kills(ex)
        res = find_kill(ms, 1, plans, KillBudget(max_forks=10 ** 6), gd=gd, expand=lat.siblings)
        _assert_native(res)
        print(f"{map_name} r{rnd} cash {ms.players[0].cash:.0f}: exhaustive {len(kills)} robust kills of "
              f"{len(plans)} plans ({ex.forks} forks); finder {res.verdict} "
              f"{res.best.plan.key if res.best else ''} ({res.forks} forks)")
        if kills:
            assert res.verdict == "kill" and res.best is not None
        else:
            held += 1
            assert not any(v.kill for v in ex.evaluated) or res.verdict != "kill"
            assert res.verdict in ("none", "fragile") and res.best is None
            if not any(v.kill for v in ex.evaluated):
                assert res.verdict == "none" and res.fragile is None
    assert held >= 1, f"{map_name}: every board fell to a real-cash rush"


def test_forks_are_native_and_deterministic(gd):
    from bloonsim import fast

    ms = boards(gd, "park")[13]
    before = dict(fast.FALLBACK_TICKS)
    lat, plans = _lattice(gd, ms, cash=2500.0, plans=24)
    a = find_kill(ms, 1, plans, KillBudget(max_forks=16), gd=gd, attacker_cash=2500.0, expand=lat.siblings)
    lat2, plans2 = _lattice(gd, ms, cash=2500.0, plans=24)
    b = find_kill(ms, 1, plans2, KillBudget(max_forks=16), gd=gd, attacker_cash=2500.0, expand=lat2.siblings)
    assert dict(fast.FALLBACK_TICKS) == before  # not one tick on the Python engine
    _assert_native(a)
    da, db = a.as_dict(), b.as_dict()
    da.pop("wall_s"), db.pop("wall_s")
    assert da == db
    assert a.forks <= 16


def test_reactions_can_save_the_defender(gd):
    """A plan that kills a passive defender but not one that reacts is reported fragile, with the reactions
    that save it (the trace tells which)."""
    ms = boards(gd, "park")[8]
    lat, plans = _lattice(gd, ms, cash=900.0, plans=40)
    res = find_kill(ms, 1, plans, EXHAUSTIVE, gd=gd, attacker_cash=900.0)
    _assert_native(res)
    for v in res.evaluated:
        if v.kill:
            assert v.robust is not None and "all" in v.reactions
            if not v.robust:
                assert v.reactions["all"] in ("held", "unresolved")


def test_search_player_uses_the_finder_and_logs_the_trace(gd):
    """SearchPlayer with ``kill_finder`` (default) thinks with the finder and logs every evaluated plan; the
    legacy kill check stays selectable (``kill_finder=False``)."""
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    def run(spec):
        p0 = SearchPlayer(preset(spec), gd=gd)
        p1 = make_player("easy", gd)
        cfg = MatchConfig(map_name="park", seed=1, max_round=3, core="cpp_full",
                          loadouts=(Loadout(loadout_towers(p0)), Loadout(loadout_towers(p1))))
        m = Match.new(cfg, gd)
        p0.bind_match(m, 0)
        slots = (PlayerSlot(p0, 6), PlayerSlot(p1, 6))
        start_players(m, slots)
        while m.result is None:
            drive(m, slots, 300)
        return p0

    # the defender's sell-and-upgrade cash: the default cash model (lenient) and the worst case (decision/bounds.py)
    for spec in ("attack_only,kill_finder_forks=6", "attack_only,kill_finder_forks=6,cash_bound=worst_case"):
        p = run(spec)
        kills = [t for t in p.thinks if t.kind == "kill"]
        assert kills and not any("search_error" in o for o in p.orders), p.orders
        assert p.kill_trace and {"tick", "round", "plan", "verdict", "lives_taken", "reactions"} <= set(p.kill_trace[0])
        assert all(t.forks <= 6 for t in kills)
        # the cash model's regime per think (reports only): "eco" before bank_min_round, "bound" for the worst case
        want = "bound" if "worst_case" in spec else "eco"
        assert all(r["cash_regime"] == want for r in p.kill_trace) and all(t.cash_regime == want for t in kills)
        rep = p.report()
        assert rep["thinks"]["kill"]["cash_regimes"] == {want: len(kills)}
        assert rep["cash_regimes"] and all(r[2] == want for r in rep["cash_regimes"])
    legacy = run("legacy_kill,defence=0")
    assert [t for t in legacy.thinks if t.kind == "kill"] and not legacy.kill_trace
    assert not any("search_error" in o for o in legacy.orders), legacy.orders


def test_defender_cash_decides_robustness(gd):
    """I4 (REVIEW_CORRECTNESS_2026-10-19): the defender's cash funds its sell-and-upgrade reaction, so a kill robust
    against a defender funded with a low (lenient) estimate can be fragile against the same board with the upper
    bound; SearchPlayer therefore funds the kill finder's defender with ``cash_hi`` (``belief.build_belief``
    ``consumer="kill"``; test_rush_reactions checks the wiring)."""
    from bloonsim.match.snapshot import clone_state

    ms = boards(gd, "park")[13]
    plans = _lattice(gd, ms, cash=2500.0, plans=40)[1]

    def robust_with(cash):
        st = clone_state(ms, drop_events=True)
        st.players[1].cash = cash
        return set(_robust_kills(find_kill(st, 1, plans, EXHAUSTIVE, gd=gd, attacker_cash=2500.0)))

    low, high = robust_with(0.0), robust_with(3000.0)
    assert low - high, (sorted(low), sorted(high))  # robust on the lenient side only: not a kill with the bound


def test_frozen_defender_cap(gd):
    """A kill fork whose death comes after the no-rush fork's first natural leak is not the rush's (the defender's
    board is frozen in the fork while the real one keeps building): reported unresolved when the finder runs its
    baseline (park r13 meta board: the frozen board leaks 60 lives to the natural rounds before 40 x Pink kills)."""
    ms = boards(gd, "park")[13]
    plans = sorted(_lattice(gd, ms, cash=2500.0, plans=40)[1], key=lambda p: (p.cost, p.key))[:3]
    bud = dict(max_forks=200, refine_forks=0, stop_at_first_robust=False, prune_margin=None, cost_prune=False,
               report_reactions=False)
    raw = find_kill(ms, 1, plans, KillBudget(baseline=False, **bud), gd=gd, attacker_cash=2500.0)
    cap = find_kill(ms, 1, plans, KillBudget(baseline=True, **bud), gd=gd, attacker_cash=2500.0)
    _assert_native(cap)
    assert cap.natural_leak is not None and raw.natural_leak is None
    killed = {v.plan.key: v for v in raw.evaluated if v.kill}
    late = [k for k, v in killed.items() if v.death_tick >= cap.natural_leak]
    assert late, (cap.natural_leak, {k: v.death_tick for k, v in killed.items()})
    by_key = {v.plan.key: v for v in cap.evaluated}
    for k in late:
        assert by_key[k].verdict == "unresolved" and "frozen defender" in by_key[k].note, by_key[k].as_dict()
    for v in cap.evaluated:
        if v.kill:
            assert v.death_tick < cap.natural_leak


@pytest.mark.slow
def test_sent_kills_match_the_played_outcome(gd):
    """Park, search vs meta, seed 1, to round 22 (``tools/bench_trigger.py match``): every robust kill the player
    sends must kill in the played match when the match lasts past the fork's death tick (shifted by the order's
    delay after the think). Before the frozen defender cap 3-4 kills went out at rounds 20-21, every send issued,
    and meta finished on 150 lives (a single 1xZebraSpaced1 was a 150-life "kill": the frozen board's natural
    leaks)."""
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    p = SearchPlayer(preset("default"), gd=gd)
    q = make_player("meta", gd)
    cfg = MatchConfig(map_name="park", seed=1, max_round=22, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(p)), Loadout(loadout_towers(q))))
    m = Match.new(cfg, gd)
    p.bind_match(m, 0)
    thinks: list = []
    real = p._kill_finder_think

    def spy(obs, belief, cash, gate=None):
        res = real(obs, belief, cash, gate)
        thinks.append((obs.tick, res))
        return res

    p._kill_finder_think = spy
    slots = (PlayerSlot(p, 6), PlayerSlot(q, 6))
    start_players(m, slots)
    lives: list[tuple[int, int]] = []
    while m.result is None:
        drive(m, slots, 6)
        lives.append((m.state.tick, int(m.state.players[1].lives)))
    end = m.state.tick
    checked = []
    for o in p.orders:
        w = o.split()
        if w[2:3] != ["kill"] or w[3] in ("expired", "issued"):
            continue
        tick, key = int(w[0][1:]), w[3]
        th = [(t, r) for t, r in thinks if t <= tick and r.best is not None and r.best.plan.key == key]
        assert th, o
        t, r = th[-1]
        v = r.best
        assert v.robust and v.verdict == "kill"
        due = v.death_tick + (tick - t) + 600  # the sends left (tick - t) after the think; 10 s of slack
        if due > end:
            continue  # the match ended before the fork's death: nothing to compare
        after = [lv for tk, lv in lives if tick <= tk <= due]
        checked.append((o, min(after)))
        assert min(after) <= 0 or (m.result.winner == 0), (o, v.as_dict(), min(after), r.natural_leak)
    print("sent kills checked against the play:", checked, "kill gate", p.kill_gate_stats)


@pytest.mark.slow
def test_timing_forks_and_plans_per_second(gd):
    """Forks/s and plans/s of the finder on the round-13 and round-22 boards (printed; the budget policy in
    docs/decision/DESIGN.md "Kill finder" is derived from these numbers)."""
    from bloonsim.analysis._core import prepare_fork
    from bloonsim.fast.rollout import Rollout

    out = []
    for map_name in MAPS:
        for rnd in (13, 22):
            ms = boards(gd, map_name)[rnd]
            lat, plans = _lattice(gd, ms, cash=3000.0, plans=24)
            res = find_kill(ms, 1, plans, KillBudget(max_forks=24, stop_at_first_robust=False, cost_prune=False),
                            gd=gd, attacker_cash=3000.0)
            out.append(res)
            # raw fork speed: a 30 s and a 60 s fork without a rush (clone + native step)
            base = Rollout(prepare_fork(ms, keep_alive=[0]), gd, copy=False, require_native=True)
            for secs in (30, 60):
                t0 = time.perf_counter()
                n = 5
                for _ in range(n):
                    base.clone().step(secs * 60)
                dt = (time.perf_counter() - t0) / n
                print(f"{map_name} r{rnd}: raw {secs}s fork {dt * 1e3:.1f} ms ({secs * 60 / dt:.0f} ticks/s, "
                      f"{0.1 / dt:.1f} per 0.1 s)")
            print(f"{map_name} r{rnd}: {res.forks} forks {res.ticks} ticks in {res.wall_s:.3f} s "
                  f"({res.forks / res.wall_s:.1f} forks/s, {res.ticks / max(res.forks, 1) / 60:.1f} s per fork)")
    st = finder_stats(out)
    print("finder:", {k: round(v, 1) for k, v in st.items()})
    assert st["forks_per_s"] > 0 and st["plans_per_s"] > 0
