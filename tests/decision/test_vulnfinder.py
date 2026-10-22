"""Vulnerability finder (decision/vulnfinder.py) and the reaction policy (decision/reactions.py), B3.

Boards: the meta strategy against itself on Park, snapshotted at round 10 (full-tick C++ engine, ~6 s), the
defender is player 1, the attacker (the opponent whose rushes are judged) player 0. Variants of that board:

* ``rhs``: Tower Boost used up (Red Hot Spikes is the only power left);
* ``farms``: four Banana Farms added, every power used up, no cash (only selling the farms funds upgrades).

Checked:

* a rush held only with Red Hot Spikes, one held only with the farm sell + upgrades, one held by nothing (every
  single reaction forked);
* **B3 acceptance**: the fork's verdict, lives lost, first leak tick and reaction ticks equal the played match's
  when the same policy executes the reaction live (a :class:`PolicyPlayer` defender, a :class:`PlanSender`
  attacker), for a Tower Boost-dependent rush (with and without the boost), the Red Hot Spikes rush and the
  sell-and-upgrade rush;
* every fork is native (strict forks: no ``error`` verdict), and the timing (forks per 0.1 s);
* the policy rules (trigger gate, delay, retries, keep-last rule) and the SearchPlayer hook (default on, legacy
  threat path selectable, decision trace).
"""

from __future__ import annotations

import time

import pytest

from bloonsim.decision.reactions import (PowerReserve, Reaction, ReactionConfig, ReactionPolicy, ReactionView,
                                         power_allowed, reaction_catalogue, reaction_set_key)
from bloonsim.decision.vulnfinder import (PlanSender, PolicyPlayer, VulnBudget, VulnForker, find_vulnerabilities,
                                         reaction_sets)

pytestmark = pytest.mark.needs_game_data

ME = 1
PERIOD = 6
_BOARDS: dict[str, object] = {}


def _base(gd):
    if "base" not in _BOARDS:
        from bloonsim.decision.arena import loadout_towers, make_player
        from bloonsim.match.config import Loadout, MatchConfig
        from bloonsim.match.match import Match
        from bloonsim.match.runner import PlayerSlot, drive, start_players
        from bloonsim.match.snapshot import clone_state

        ps = [make_player("meta", gd), make_player("meta", gd)]
        cfg = MatchConfig(map_name="park", seed=1, core="cpp_full",
                          loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
        m = Match.new(cfg, gd)
        slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
        start_players(m, slots)
        while m.result is None and m.state.round.current < 10:
            drive(m, slots, 60)
        assert m.result is None
        _BOARDS["base"] = clone_state(m.state, drop_events=True)
    return _BOARDS["base"]


def _exhaust(ms, prefixes):
    for t in ms.players[ME].powers:
        if any(t.power.startswith(p) for p in prefixes):
            t.uses = t.max_uses


def _add_farms(ms, gd, n):
    import numpy as np

    from bloonsim.match.actions import PlaceTower
    from bloonsim.match.match import Match
    from bloonsim.players.scripted import FieldGeometry, SpotPlanner

    sd = ms.sides[ME]
    sp = SpotPlanner(FieldGeometry.from_game_data(gd, sd.map_name, sd.map_side, ("BananaFarm",)), 8.0)
    valid = sp.valid("BananaFarm")
    cash0 = ms.players[ME].cash
    ms.players[ME].cash = cash0 + 100000.0
    m = Match.from_state(ms, gd)
    placed = 0
    for i in np.argsort(-sp.score("farm", 0.0), kind="stable"):
        if placed >= n:
            break
        if not valid[i]:
            continue
        sa = m.submit(ME, [PlaceTower("BananaFarm", float(sp.cand[i, 0]), float(sp.cand[i, 1]))])[0]
        m.step(1)
        if any(r.seq == sa.seq and r.accepted for r in m.state.action_results):
            placed += 1
    assert placed == n
    m.state.players[ME].cash = cash0
    return m.state


def board(gd, kind: str):
    from bloonsim.match.snapshot import clone_state

    if kind not in _BOARDS:
        ms = clone_state(_base(gd), drop_events=True)
        if kind == "rhs":
            _exhaust(ms, ("TowerPower",))
        elif kind == "farms":
            ms = _add_farms(ms, gd, 4)
            _exhaust(ms, ("TowerPower", "TrackPower"))
            ms.players[ME].cash = 0.0
            ms = clone_state(ms, drop_events=True)
        _BOARDS[kind] = ms
    return clone_state(_BOARDS[kind], drop_events=True)


def plan_named(gd, ms, cash, key, n=16):
    from bloonsim.decision.rushes import lattice_for_state

    plans = lattice_for_state(ms, 1 - ME, gd, cash=cash, max_variants=6, max_pairs=2,
                              spacing_options="allout").plans(n)
    hit = [p for p in plans if p.key == key]
    assert hit, (key, [p.key for p in plans])
    return hit[0], plans


def setup(gd, kind, cash, *, min_rbe=20.0, track_fraction=None):
    ms = board(gd, kind)
    cfg = ReactionConfig(min_rbe=min_rbe)
    if track_fraction is not None:
        cfg = ReactionConfig(min_rbe=min_rbe, track_fraction=track_fraction)
    pol = ReactionPolicy(gd, ME, cfg)
    vf = VulnForker(ms, ME, gd, attacker_cash=cash, tolerance=0, next_decision=ms.tick, period=PERIOD)
    cat = {r.key: r for r in reaction_catalogue(vf._ms, gd, ME, pol.cfg)}
    return ms, pol, vf, cat


def all_singles(vf, pol, plan, cat, tick):
    """{set key: ForkOutcome} for no reaction and every single reaction."""
    out = {"none": vf.run_vuln(plan, pol.fork_copy((), tick))}
    for r in cat.values():
        out[r.key] = vf.run_vuln(plan, pol.fork_copy((r,), tick), set_key=r.key)
    return out


def play(gd, vf, plan, reactions, cfg, end_tick):
    """The played match from the fork's prepared state: PlanSender attacker (every tick), PolicyPlayer defender
    (every PERIOD ticks) armed with ``reactions``. Returns (lives lost, first leak tick, issued)."""
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    st = clone_state(vf._ms)
    m = Match.from_state(st, gd)
    pol = ReactionPolicy(gd, ME, cfg)
    pol.arm(reactions, st.tick)
    dp = PolicyPlayer(pol)
    slots = (PlayerSlot(player=PlanSender(plan), decision_period_ticks=1),
             PlayerSlot(player=dp, decision_period_ticks=PERIOD))
    start_players(m, slots)
    lives0 = m.state.players[ME].lives
    first = None
    while m.state.tick < end_tick and m.result is None:
        drive(m, slots, 1)
        if first is None and m.state.players[ME].lives < lives0:
            first = m.state.tick - 1
    return lives0 - m.state.players[ME].lives, first, tuple(dp.issued)


def assert_fork_equals_play(gd, vf, pol, plan, rs):
    o = vf.run_vuln(plan, pol.fork_copy(rs, vf.tick0), set_key=reaction_set_key(rs))
    assert o.verdict != "error", o.note
    lost, leak, issued = play(gd, vf, plan, rs, pol.cfg, o.end_tick)
    assert (lost, leak) == (o.lives_lost, o.leak_tick), (reaction_set_key(rs), o.as_dict(), lost, leak)
    assert issued == o.reactions, (issued, o.reactions)
    played_verdict = "held" if lost <= vf.tolerance + vf.allowance else "broken"
    assert played_verdict == ("held" if o.held else "broken")
    return o


# ------------------------------------------------------------------------------------------------------------------
# reactions that hold (and one that does not)
# ------------------------------------------------------------------------------------------------------------------

#: Red Hot Spikes spot for the "rhs" board: since the trigger is the first bloon on our track (B4a, not the wave
#: becoming queue head ~1 s earlier), the default 0.85 of the route is reached too late for the 6xWhite rush (2 lives
#: lost); at 0.7 it holds it, and nothing else does
RHS_TRACK = 0.7


def test_held_only_with_red_hot_spikes(gd):
    ms, pol, vf, cat = setup(gd, "rhs", 1100.0, track_fraction=RHS_TRACK)
    assert "RedHotSpikes" in cat and "Boost" not in cat  # Tower Boost used up: not executable, not offered
    plan, _ = plan_named(gd, ms, 1100.0, "6xWhiteSpaced1+r|allout")
    res = all_singles(vf, pol, plan, cat, ms.tick)
    assert not res["none"].held
    assert res["RedHotSpikes"].held, res["RedHotSpikes"].as_dict()
    assert [k for k, o in res.items() if o.held] == ["RedHotSpikes"], {k: o.verdict for k, o in res.items()}
    # the finder (one plan, one start tick) finds it and arms it; the targeting change alone or with it does not hold
    rep = find_vulnerabilities(ms, ME, [plan], pol, VulnBudget(max_forks=50, max_ticks=None, baseline=False), gd=gd,
                               opp_cash=1100.0, tolerance=0, next_decision=ms.tick, period=PERIOD, gate_frac=0.0,
                               start_offsets=(0,))
    v = rep.vulns[0]
    assert v.held_by == "RedHotSpikes" and v.verdict == "held" and rep.armed_key == "RedHotSpikes", rep.as_dict()
    assert rep.safe
    # over the default start offsets (DESIGN.md "Start offsets") the hold is not robust: started 6-24 ticks later the
    # same rush breaks with Red Hot Spikes (tests/decision/test_robust.py)
    from bloonsim.decision.vulnfinder import DEFAULT_START_OFFSETS

    rep = find_vulnerabilities(ms, ME, [plan], pol, VulnBudget(max_forks=50, max_ticks=None, baseline=False), gd=gd,
                               opp_cash=1100.0, tolerance=0, next_decision=ms.tick, period=PERIOD, gate_frac=0.0,
                               start_offsets=DEFAULT_START_OFFSETS)
    assert not rep.safe and rep.vulns[0].tried["RedHotSpikes"] != "held", rep.as_dict()


def test_held_only_with_farm_sell_and_upgrades(gd):
    ms, pol, vf, cat = setup(gd, "farms", 1100.0)
    assert set(cat) == {"target:Strong", "sell_buy"}, set(cat)
    sb = cat["sell_buy"]
    assert [type(a).__name__ for a in sb.actions][:4] == ["SellTower"] * 4
    plan, _ = plan_named(gd, ms, 1100.0, "18xBlackSpaced1|allout|boost:first")
    res = all_singles(vf, pol, plan, cat, ms.tick)
    assert [k for k, o in res.items() if o.held] == ["sell_buy"], {k: o.verdict for k, o in res.items()}
    rep = find_vulnerabilities(ms, ME, [plan], pol, VulnBudget(max_forks=50, max_ticks=None, baseline=False), gd=gd,
                               opp_cash=1100.0, tolerance=0, next_decision=ms.tick, period=PERIOD, gate_frac=0.0)
    assert rep.vulns[0].held_by == "sell_buy" and rep.armed_key == "sell_buy" and rep.safe, rep.as_dict()


def test_rejected_send_is_never_a_hold_and_baseline_leaks(gd):
    """M2: a send refused for good (here: the attacker cannot pay) makes a weaker rush than the plan: the fork is
    unresolved, never held. M1: the baseline records its leaks (each plan is allowed those before its horizon)."""
    ms, pol, vf0, cat = setup(gd, "base", 1500.0)
    plan, plans = plan_named(gd, ms, 1500.0, "16xPinkGroup1|allout|boost:first")
    poor = VulnForker(ms, ME, gd, attacker_cash=10.0, tolerance=1000, next_decision=ms.tick, period=PERIOD)
    o = poor.run_vuln(plan, pol.fork_copy((), ms.tick))
    assert o.rejected and o.verdict == "unresolved" and "send rejected" in o.note, o.as_dict()
    rep = find_vulnerabilities(ms, ME, plans[:4], pol, VulnBudget(max_forks=40, max_ticks=None), gd=gd,
                               opp_cash=1500.0, tolerance=15)
    if rep.baseline_lost:
        assert rep.baseline_leaks and rep.baseline_leaks[-1][1] <= rep.baseline_lost
    assert all(a[0] <= b[0] and a[1] <= b[1] for a, b in zip(rep.baseline_leaks, rep.baseline_leaks[1:]))


def test_survive_mode_judges_only_the_live_armed_set(gd):
    """I1 (REVIEW_CORRECTNESS_2026-10-19): the counter-rush survive re-check forks the live policy as it is armed
    (``live_armed``: no catalogue, no candidate sets, no re-arming), because its verdict only clears a counter-rush
    and never arms anything. A rush only ``sell_buy`` holds is "safe" for the ordinary search but not for a live
    policy armed with a targeting change only."""
    ms, pol, vf, cat = setup(gd, "farms", 1100.0)
    plan, _ = plan_named(gd, ms, 1100.0, "18xBlackSpaced1|allout|boost:first")
    kw = dict(gd=gd, opp_cash=1100.0, tolerance=0, next_decision=ms.tick, period=PERIOD, gate_frac=0.0)
    bud = VulnBudget(max_forks=50, max_ticks=None, baseline=False)
    assert find_vulnerabilities(ms, ME, [plan], pol, bud, **kw).safe  # the ordinary search: sell_buy holds it
    pol.arm((cat["target:Strong"],), ms.tick)
    rep = find_vulnerabilities(ms, ME, [plan], pol, bud, live_armed=True, **kw)
    assert not rep.safe and rep.armed_key == "target:Strong" and rep.catalogue == (), rep.as_dict()
    assert all(t["set"] == "live:target:Strong" for t in rep.trace), rep.trace
    pol.arm((cat["sell_buy"],), ms.tick)
    rep = find_vulnerabilities(ms, ME, [plan], pol, bud, live_armed=True, **kw)
    assert rep.safe and rep.armed_key == "sell_buy", rep.as_dict()


def test_not_held_at_all(gd):
    ms, pol, vf, cat = setup(gd, "farms", 1100.0)
    plan, _ = plan_named(gd, ms, 1100.0, "6xLeadSpaced1+r|allout")
    res = all_singles(vf, pol, plan, cat, ms.tick)
    assert not any(o.held for o in res.values()), {k: o.verdict for k, o in res.items()}
    rep = find_vulnerabilities(ms, ME, [plan], pol, VulnBudget(max_forks=50, max_ticks=None, baseline=False), gd=gd,
                               opp_cash=1100.0, tolerance=0, next_decision=ms.tick, period=PERIOD, gate_frac=0.0)
    v = rep.vulns[0]
    assert v.held_by is None and v.verdict in ("broken", "dead") and not rep.safe, rep.as_dict()
    assert "nothing holds" in v.inferred


# ------------------------------------------------------------------------------------------------------------------
# B3 acceptance: the fork's verdict is the played outcome of the same policy
# ------------------------------------------------------------------------------------------------------------------

def test_fork_equals_played_match_boost_dependent(gd):
    ms, pol, vf, cat = setup(gd, "base", 1500.0, min_rbe=60.0)
    plan, _ = plan_named(gd, ms, 1500.0, "16xPinkGroup1|allout|boost:first")
    none = assert_fork_equals_play(gd, vf, pol, plan, ())
    boost = assert_fork_equals_play(gd, vf, pol, plan, (cat["Boost"],))
    assert not none.held and boost.held  # boost-dependent: broken without it, held with it, in fork and play
    assert boost.reactions and "TowerPower_Boost" in boost.reactions[0][1]


def test_fork_equals_played_match_rhs_and_sell_buy(gd):
    ms, pol, vf, cat = setup(gd, "rhs", 1100.0, track_fraction=RHS_TRACK)
    plan, _ = plan_named(gd, ms, 1100.0, "6xWhiteSpaced1+r|allout")
    assert assert_fork_equals_play(gd, vf, pol, plan, (cat["RedHotSpikes"],)).held
    assert not assert_fork_equals_play(gd, vf, pol, plan, (cat["target:Strong"],)).held
    ms, pol, vf, cat = setup(gd, "farms", 1100.0)
    plan, _ = plan_named(gd, ms, 1100.0, "18xBlackSpaced1|allout|boost:first")
    o = assert_fork_equals_play(gd, vf, pol, plan, (cat["sell_buy"],))
    assert o.held and sum("SellTower" in a for _, a in o.reactions) == 4


# ------------------------------------------------------------------------------------------------------------------
# [C10-7] the native head-wave accessor (Rollout.queue_head) against the exported state
# ------------------------------------------------------------------------------------------------------------------

def _export_head_pred(gd, ms, side):
    """The head-wave predicate as run_vuln.head_spawned computed it before C10-7, from an exported state: (first
    bloon spawned, ticks to the first spawn or None)."""
    from bloonsim.decision.vulnfinder import _first_spawned, _ticks_to_first_spawn

    w = ms.sides[side].spawner.send_queue[0]
    if _first_spawned(gd, w):
        return True, None
    if not any(float(m.interval_multiplier) != 1.0 for m in w.modifiers) and \
            not any(float(m.interval_multiplier) != 1.0 for m in ms.sides[side].spawn_modifiers):
        return False, _ticks_to_first_spawn(w)
    return False, None


def _b3_forks(gd):
    """The B3 boards' forks: every single reaction (and none) on the named plan of each board, and the no-reaction
    fork of the first 8 lattice plans of each board. Returns [(board, set key, ForkOutcome)]."""
    named = {"base": (1500.0, "16xPinkGroup1|allout|boost:first", dict(min_rbe=60.0)),
             "rhs": (1100.0, "6xWhiteSpaced1+r|allout", dict(track_fraction=RHS_TRACK)),
             "farms": (1100.0, "18xBlackSpaced1|allout|boost:first", {})}
    out = []
    for kind, (cash, key, kw) in named.items():
        ms, pol, vf, cat = setup(gd, kind, cash, **kw)
        plan, plans = plan_named(gd, ms, cash, key)
        for k, o in all_singles(vf, pol, plan, cat, ms.tick).items():
            out.append((kind, f"{plan.key}/{k}", o))
        for p in plans[:8]:
            out.append((kind, f"{p.key}/none", vf.run_vuln(p, pol.fork_copy((), ms.tick))))
    return out


def test_queue_head_accessor_equals_export(gd, monkeypatch):
    """C10-7: at every decision tick of the B3 boards' forks where run_vuln reads the head wave, the accessor's tuple
    equals the one read from the exported state and its predicate (``_head_state``) equals the exported-state
    predicate of the code before C10-7; the fork outcomes equal those of forks reading the head from the export. Not
    vacuous: both predicate values and predicted spawn ticks occur, planted wrong tuples disagree, and a planted wrong
    accessor changes fork outcomes."""
    from bloonsim.decision.vulnfinder import _head_state
    from bloonsim.fast.rollout import Rollout, queue_head_of

    def outcomes(forks):
        return [(b, k, o.as_dict()) for b, k, o in forks]

    native = Rollout.queue_head
    got = _b3_forks(gd)  # the accessor as shipped (no export)
    assert all(o.verdict != "error" for _, _, o in got)

    # the records: forks reading the head from the export (the code before C10-7) give the same outcomes
    monkeypatch.setattr(Rollout, "queue_head", lambda self, side: queue_head_of(self.state, side, self.gd))
    assert outcomes(_b3_forks(gd)) == outcomes(got)

    # every head read, and every step boundary of the forks (each decision tick is one) with a non-empty queue on
    # either side: accessor tuple == exported tuple, accessor predicate == exported-state predicate
    seen = []  # (accessor tuple, exported-state predicate) at the head reads
    bounds = [0, 0]  # step boundaries checked, of them with an unspawned head

    def compare(r, side):
        h = native(r, side)
        assert r.is_native  # the B3 forks are native: the accessor is the Sim's, not the Python fallback
        ms = r.state
        assert h == queue_head_of(ms, side, r.gd), (h, queue_head_of(ms, side, r.gd))
        old = _export_head_pred(gd, ms, side)
        assert _head_state(h) == old, (h, old)
        return h, old

    def checked(self, side):
        h, old = compare(self, side)
        seen.append((h, old))
        return h

    step = Rollout.step

    def checked_step(self, n=1, *, stop=None):
        done = step(self, n, stop=stop)
        for side in (0, 1):
            if self.is_native and self.queue_len(side):
                _, old = compare(self, side)
                bounds[0] += 1
                bounds[1] += not old[0]
        return done

    monkeypatch.setattr(Rollout, "queue_head", checked)
    monkeypatch.setattr(Rollout, "step", checked_step)
    assert outcomes(_b3_forks(gd)) == outcomes(got)
    monkeypatch.setattr(Rollout, "step", step)
    n_spawned = sum(1 for _, old in seen if old[0])
    n_pred = sum(1 for _, old in seen if old[1] is not None)
    assert n_spawned and n_pred and len(seen) > n_spawned, (len(seen), n_spawned, n_pred)
    assert bounds[0] > len(seen) and bounds[1], bounds
    print(f"C10-7: {len(got)} forks, {len(seen)} head reads ({n_spawned} spawned, {n_pred} predicted), "
          f"{bounds[0]} step boundaries with a queue ({bounds[1]} unspawned heads): all equal")

    # planted wrong tuples: the remaining count on the wrong side of the quantity, or a timer one interval early
    assert all(h[2] is not None for h, _ in seen)  # every head is a send (quantity known)
    for h, old in seen:
        bs, rem, q, timer, iv, mod = h
        wrong = (bs, q if old[0] else q - 1, q, timer, iv, mod)
        assert _head_state(wrong) != old, (h, wrong)
        if old[1] is not None and iv > 0:
            assert _head_state((bs, rem, q, timer - 2 * iv, iv, mod)) != old, h

    # a planted wrong accessor (the head never spawned, no prediction) changes what the forks' policies see
    def never_spawned(self, side):
        h = native(self, side)
        return None if h is None else (h[0], h[2], h[2], h[3], h[4], True)

    monkeypatch.setattr(Rollout, "queue_head", never_spawned)
    bad = _b3_forks(gd)
    diff = [k for (_, k, o), (_, _, p) in zip(got, bad) if o.as_dict() != p.as_dict()]
    assert diff, "a wrong head accessor changed no fork outcome: the equality above would be vacuous"


# ------------------------------------------------------------------------------------------------------------------
# the finder on a real board: native forks, report, timing
# ------------------------------------------------------------------------------------------------------------------

def test_finder_native_report_and_timing(gd):
    from bloonsim.decision.rushes import lattice_for_state

    ms = board(gd, "base")
    pol = ReactionPolicy(gd, ME, ReactionConfig())
    plans = lattice_for_state(ms, 1 - ME, gd, cash=1500.0, max_variants=6, max_pairs=2,
                              spacing_options="allout").plans(12)
    t0 = time.perf_counter()
    rep = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=10 ** 6, max_ticks=None), gd=gd,
                               opp_cash=1500.0, tolerance=15)
    wall = time.perf_counter() - t0
    errors = [t for t in rep.trace if t["verdict"] == "error"]
    assert not errors, errors[:3]
    assert len(rep.vulns) == len(plans) and not rep.exhausted
    assert rep.forks == len(rep.trace)
    sev = [v.severity() for v in rep.vulns]
    assert sev == sorted(sev)  # worst first
    for v in rep.vulns:
        assert v.verdict in ("held", "broken", "dead", "unresolved")
        if v.held_by not in (None, "none"):
            assert v.tried.get(v.held_by) == "held"
    # deterministic
    rep2 = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=10 ** 6, max_ticks=None), gd=gd,
                                opp_cash=1500.0, tolerance=15)
    assert [(v.plan.key, v.verdict, v.held_by) for v in rep.vulns] == \
        [(v.plan.key, v.verdict, v.held_by) for v in rep2.vulns]
    per_tenth = rep.forks / wall * 0.1
    print(f"park r10: {len(plans)} plans, {rep.forks} forks ({rep.ticks} ticks) in {wall:.2f} s: "
          f"{per_tenth:.1f} rush x reaction forks per 0.1 s, {rep.ticks / wall:.0f} ticks/s; armed {rep.armed_key}; "
          f"{len(rep.failing)} failing")
    # the measured rate is printed only (M4: a wall-time floor is flaky on a loaded machine; bench_forkpool times it)


def test_budget_is_respected(gd):
    from bloonsim.decision.rushes import lattice_for_state

    ms = board(gd, "base")
    pol = ReactionPolicy(gd, ME, ReactionConfig())
    plans = lattice_for_state(ms, 1 - ME, gd, cash=1500.0, max_variants=6, max_pairs=2,
                              spacing_options="allout").plans(12)
    rep = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=5), gd=gd, opp_cash=1500.0, tolerance=15)
    assert rep.forks <= 5 + 1  # the armed-set verification may not exceed it either (checked before each fork)
    assert rep.exhausted
    assert not rep.safe and not rep.complete and rep.unjudged  # 12 plans, 5 forks: some plans have no verdict


def test_exhausted_report_is_not_safe(gd):
    """B1 (REVIEW_CORRECTNESS_2026-10-19): a report the budget cut before every plan was judged is never safe (it was
    ``safe=True`` with 0 plans judged at ``max_forks=1``), and every plan's no-reaction fork comes before any
    reaction set, so a budget of baseline + one fork per plan judges (or infers) every plan."""
    from bloonsim.decision.rushes import lattice_for_state

    ms = board(gd, "base")
    pol = ReactionPolicy(gd, ME, ReactionConfig())
    plans = lattice_for_state(ms, 1 - ME, gd, cash=6000.0, max_variants=6, max_pairs=2,
                              spacing_options="allout").plans(12)
    for n in (1, 2, 3):
        rep = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=n), gd=gd, opp_cash=6000.0,
                                   tolerance=15)
        assert rep.exhausted and not rep.complete and not rep.safe, (n, rep.as_dict())
        assert rep.status in ("unresolved", "unsafe")
        assert len(rep.vulns) + sum(1 for u in rep.unjudged if not u.endswith("[armed]")) == len(plans)
    rep = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=1 + len(plans), max_ticks=None), gd=gd,
                               opp_cash=6000.0, tolerance=15)
    assert len(rep.vulns) == len(plans)  # phase 1: every plan has its own fork or a pruning inference
    assert not [u for u in rep.unjudged if not u.endswith("[armed]")]
    full = find_vulnerabilities(ms, ME, plans, pol, VulnBudget(max_forks=200, max_ticks=None), gd=gd,
                                opp_cash=6000.0, tolerance=15)
    assert full.complete and not full.safe and full.status == "unsafe" and full.failing


# ------------------------------------------------------------------------------------------------------------------
# policy rules (no forks)
# ------------------------------------------------------------------------------------------------------------------

def test_policy_gate_delay_retry_and_keep_last(gd):
    from bloonsim.match.actions import ActivatePower

    cfg = ReactionConfig(min_rbe=50.0, delay_ticks=12, window_s=2.0, retries=2, on_leak=False)
    pol = ReactionPolicy(gd, 1, cfg)
    act = ActivatePower("TowerPower_Boost")
    pol.arm((Reaction("Boost", "power", (act,), 10.0, power="TowerPower_Boost"),), 0)
    assert pol.decide(ReactionView(0, 150, started=(30,))) == []  # below the gate
    assert pol.decide(ReactionView(200, 150, started=(30,))) == []  # the first 30 left the 2 s window
    assert pol.decide(ReactionView(206, 150, started=(30,))) == []  # 60 >= 50: triggered, waiting for the delay
    assert pol.triggered_at == 206
    assert pol.decide(ReactionView(212, 150)) == []
    assert pol.decide(ReactionView(218, 150)) == [act]  # trigger + 12
    assert pol.decide(ReactionView(224, 150, results=((act, False, "power_not_ready"),))) == [act]  # retry 1
    assert pol.decide(ReactionView(230, 150, results=((act, False, "power_not_ready"),))) == [act]  # retry 2
    assert pol.decide(ReactionView(236, 150, results=((act, False, "power_not_ready"),))) == []  # retries spent
    assert pol.idle
    # a fork copy carries the memory and arms its own set later
    p2 = pol.fork_copy((act_set := (Reaction("Boost", "power", (act,), 10.0),)), 300, 10.0)
    assert p2.window == pol.window and p2.armed == pol.armed and not p2.idle
    assert p2.decide(ReactionView(300, 150, started=(10,))) == []  # armed at 300 (gate 50: the floor wins)
    assert p2.armed == act_set and p2.gate_rbe == 50.0
    # leak trigger
    pol3 = ReactionPolicy(gd, 1, ReactionConfig(min_rbe=1e9, delay_ticks=0, on_leak=True))
    pol3.arm((Reaction("Boost", "power", (act,), 10.0),), 0)
    assert pol3.decide(ReactionView(6, 150)) == []
    assert pol3.decide(ReactionView(12, 149)) == [act]
    # keep-last rule (meta.json tower_boost: keep_one_until_round 14, emergency_lives 40)
    kc = ReactionConfig(reserves=(("TowerPower_Boost", PowerReserve(14, 40)),))
    assert not power_allowed(kc, "TowerPower_Boost", 1, 10, 150)
    assert power_allowed(kc, "TowerPower_Boost", 1, 10, 40)
    assert power_allowed(kc, "TowerPower_Boost", 1, 14, 150)
    assert power_allowed(kc, "TowerPower_Boost", 2, 10, 150)


def test_catalogue_and_sets(gd):
    ms = board(gd, "base")
    cat = reaction_catalogue(ms, gd, ME, ReactionConfig())
    keys = [r.key for r in cat]
    assert {"Boost", "RedHotSpikes", "target:Strong"} <= set(keys)
    assert [r.price for r in cat] == sorted(r.price for r in cat)
    sets, joint, rescue = reaction_sets(cat, 3)
    assert {r.kind for r in joint} <= {"power", "ability", "sell_buy"}
    assert all(len(s) <= 2 for s in sets)
    assert any(any(r.kind == "target" for r in s) for s in rescue)
    # the scripted keep-last rule reaches the catalogue: with one Tower Boost use left before round 14, it is not
    # offered (meta.json tower_boost keep_one_until_round 14)
    from bloonsim.decision.arena import strategy_config
    from bloonsim.match.snapshot import clone_state

    st = clone_state(ms, drop_events=True)
    for t in st.players[ME].powers:
        if t.power == "TowerPower_Boost":
            t.uses = t.max_uses - 1
    rc = ReactionConfig.from_script(strategy_config("meta"))
    assert "Boost" not in [r.key for r in reaction_catalogue(st, gd, ME, rc)]


def test_checkpoint_judge(gd):
    """The checkpoint evaluation's held verdict from the finder: a small bound holds, a large one does not, and a
    plan step bought at the fork point is applied (the judge runs on the checkpoint's round unlocks)."""
    from types import SimpleNamespace

    from bloonsim.decision.vulnfinder import checkpoint_judge

    ms = board(gd, "base")
    pol = ReactionPolicy(gd, ME, ReactionConfig())
    # 30 forks: the small bound's plans hold at offset 0 and need their start offsets (and a reaction for the one that
    # breaks at offset 36); 8 forks judged them at one start tick only (the rule before "Start offsets")
    judge = checkpoint_judge(gd, ME, pol, max_forks=30, max_plans=4)
    small = SimpleNamespace(round=10, opp_cash_hi=200.0, opp_income_hi=500.0)
    big = SimpleNamespace(round=10, opp_cash_hi=6000.0, opp_income_hi=500.0)
    ok_small, why_small = judge(small, ms, ())
    ok_big, why_big = judge(big, ms, ())
    assert ok_small, why_small
    assert not ok_big and "NOT held" in why_big, why_big


# ------------------------------------------------------------------------------------------------------------------
# the SearchPlayer hook
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("preset_name", ["default", "worst_case", "default,vuln_finder=0"])
def test_search_player_hook(gd, preset_name):
    """The live threat think with the vulnerability finder, under the default cash model (lenient) and the worst
    case (the cash bound before 2026-10-19: decision/bounds.py); with the finder off no threat think runs (the
    legacy threat check was removed 2026-10-19)."""
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    ps = [make_player(f"search:{preset_name},attack=0", gd), make_player("meta", gd)]
    cfg = MatchConfig(map_name="park", seed=1, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
    m = Match.new(cfg, gd)
    ps[0].bind_match(m, 0)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
    start_players(m, slots)
    while m.result is None and m.state.round.current < 5:
        drive(m, slots, 600)
    p = ps[0]
    assert not [o for o in p.orders if "error" in o], p.orders
    threats = [t for t in p.thinks if t.kind == "threat"]
    assert bool(threats) == (preset_name in ("default", "worst_case"))
    if preset_name in ("default", "worst_case"):
        assert p.reactions is not None and p.vuln_trace
        assert all(t["verdict"] != "error" for t in p.vuln_trace)
        assert all(t.outcome.startswith("armed ") for t in threats)
    else:
        assert p.reactions is None and not p.vuln_trace
