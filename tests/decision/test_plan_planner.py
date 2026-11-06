"""The v2 planner core (``bloonsim/decision/plan/forks.py`` / ``planner.py``; docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md
§1-§5): the ``"plan"`` fork recipe (``VulnForker.run_plan``, forkpool job kind ``"plan"``) on a synthetic Park position,
its determinism through the process pool, ``decide()`` on that position in-process with a tiny budget, and the
named live position m19:t8704 (skipped without the git-ignored session)."""

from __future__ import annotations

import time
from dataclasses import replace

import pytest

from bloonsim.match.config import Loadout, MatchConfig
from tests.decision._live_positions import requires

TOWERS = ("DartMonkey", "BananaFarm", "TackTower")


@pytest.fixture(scope="module")
def park(park_match):
    return park_match.state


_OBS: dict = {}


@pytest.fixture(scope="module")
def park_match(gd):
    """A Park match driven to round 3: one Dart on both boards (the reactions' placement rule)."""
    from bloonsim.decision.reactions import placement_candidates
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="park", seed=7, core="cpp_full", loadouts=(Loadout(TOWERS), Loadout(TOWERS)))
    m = Match.new(cfg, gd)
    for p in (0, 1):
        c = placement_candidates(m.state, gd, p, ("DartMonkey",))
        assert c, "no Dart spot on Park"
        m.submit(p, [c[0][1]])
    m.run_until(round_start=3)
    _OBS[id(m.state)] = m.observe(0)
    return m


def _new_tower_action(state, gd, me):
    from bloonsim.decision.reactions import placement_candidates

    c = placement_candidates(state, gd, me, ("TackTower",))
    assert c
    return c[0][1]


def _towers(read_state, me, typ):
    return [t for t in read_state.sides[me].towers.values() if t.kind == "tower" and t.type_name == typ]


@pytest.mark.needs_game_data
def test_run_plan_places_our_tower_and_reads_both_sides(gd, park):
    """(i) one PlaceTower at t + 48: the fork's end board has it, both SideReads populated, no error; the same job
    through a 2-worker pool gives an equal record (determinism)."""
    from bloonsim.decision.forkpool import ForkPool
    from bloonsim.decision.vulnfinder import VulnForker

    me, t = 0, int(park.tick)
    tack = _new_tower_action(park, gd, me)
    n0 = len(_towers(park, me, "TackTower"))
    vf = VulnForker(park, me, gd, sim_s=12.0)
    vf.plan_lives = tuple(int(p.lives) for p in park.players)
    job = vf.plan_job(((t + 48, tack),), None, (), t + 600, "test|none")
    o = vf.run_plan(job.ours, job.plan, job.his_reactions, int(job.end_tick), set_key=job.set_key, me=job.me)
    assert not o.error and o.verdict == "plan", o
    assert o.ours is not None and o.his is not None
    assert o.ours.def_steps >= 2 and o.his.def_steps >= 1  # our Dart + the new Tack; his Dart
    assert o.ours.lives > 0 and o.his.lives > 0 and o.end_tick >= t + 600
    # the tower is on the fork's end board: re-run on a clone and read the board itself
    w0 = time.perf_counter()
    with ForkPool(gd, workers=2, verify_recipes=True) as pool:
        vf2 = VulnForker(park, me, gd, sim_s=12.0, executor=pool)
        vf2.plan_lives = vf.plan_lives
        o2 = vf2.fork(vf2.plan_job(((t + 48, tack),), None, (), t + 600, "test|none"))
        vf2.close()
    assert time.perf_counter() - w0 < 60
    assert (o2.ours, o2.his, o2.end_tick, o2.ticks) == (o.ours, o.his, o.end_tick, o.ticks)
    hold = vf.run_plan((), None, (), t + 600, set_key="hold", me=me)
    assert o.ours.def_steps == hold.ours.def_steps + 1  # the Tack (0-0) is the one extra defence step
    assert o.ours.cash < hold.ours.cash  # paid for
    assert n0 == len(_towers(park, me, "TackTower"))  # the base is untouched


def _ctx(park, gd, **kw):
    from bloonsim.decision.plan.types import PlanContext

    me = 0
    pl = park.players[me]
    base = dict(state=park, obs=_OBS.get(id(park)), me=me, gd=gd, tick=int(park.tick), round=int(park.round.current),
                cash=float(pl.cash), free=float(pl.cash), income=float(pl.income), loadout=TOWERS,
                his_loadout=TOWERS, map_name="park", budget_forks=8)
    base.update(kw)
    return PlanContext(**base)


def _our_plan(park, gd, me=0):
    from bloonsim.decision.rushes import lattice_for_state

    lat = lattice_for_state(park, me, gd, cash=float(park.players[me].cash) + 300.0)
    plans = sorted(lat.plans(), key=lambda p: (float(p.cost), str(p.key)))
    return plans[0] if plans else None


@pytest.mark.needs_game_data
def test_fork_all_attack_forks_on_his_field_with_his_reactions(gd, park):
    """An attack candidate (our plan) under ``none`` (forker on our field, our sends stamped) and ``joint`` (forker on
    his field: our plan as the attacker's, his reactions driving him): both read without error, our lives are the
    real ones on either forker (the kill finder's keep_alive put back), the budget drops whole candidates."""
    from bloonsim.decision.plan.forks import fork_all
    from bloonsim.decision.plan.types import Branch, Candidate
    from bloonsim.match.actions import SendBloons

    plan = _our_plan(park, gd)
    if plan is None:
        pytest.skip("no affordable plan of ours on the park position")
    t = int(park.tick)
    acts = tuple(sorted(((int(pt) - int(plan.purchase_ticks[0]), SendBloons(so.bloonset, camo=so.camo,
                                                                            regrow=so.regrow))
                         for so, pt in zip(plan.sends, plan.purchase_ticks)), key=lambda x: x[0]))
    att = Candidate(label="send:" + plan.key, kind="attack", actions=acts, cost=float(plan.cost), plan=plan)
    hold = Candidate(label="hold", kind="hold", actions=(), cost=0.0)
    farm = Candidate(label="cycle:x", kind="cycle", actions=(), cost=0.0)  # below attack in KINDS
    brs = [Branch("none", 0.5), Branch("joint", 0.5, reaction_set=("sell_buy", "income"), delay=60)]
    ctx = _ctx(park, gd, budget_forks=3)
    info: dict = {}
    w0 = time.perf_counter()
    out = fork_all(ctx, [hold, att, farm], lambda c: brs, t + 600, info=info)
    assert time.perf_counter() - w0 < 60
    # distinct forks: hold 1 (joint drives nothing without a send of ours), attack 2, cycle 1 > 3: the cycle dropped
    assert set(out) == {"hold", att.label} and info["dropped"] == ("cycle:x",)
    # KINDS priority: targeting outranks attack (orchestrator 2026-11-05), so a targeting filler drops the attack
    tgt = Candidate(label="tgt:x", kind="targeting", actions=(), cost=0.0)
    from bloonsim.decision.plan.forks import _budget

    kept, gone = _budget([(hold, brs), (att, brs), (tgt, brs)], 3)
    assert [c.label for c, _ in kept] == ["hold", "tgt:x"] and gone == [att.label]
    assert info["jobs"] == 3 and info["shared"] == 1 and info["forks"] >= 3
    lives = [int(p.lives) for p in park.players]
    for label, rows in out.items():
        assert [o.branch.key for o in rows] == ["none", "joint"]
        for o in rows:
            assert not o.error, (label, o.branch.key, o.error)
            assert 0 <= o.ours.lives <= lives[0] and 0 <= o.his.lives <= lives[1], (label, o.branch.key)
            for s in (o.ours, o.his):  # a death ends the fork and is read as such (never the keep_alive lives)
                assert s.dead == (s.lives <= 0) and (s.death_tick is not None) == s.dead, (label, o.branch.key, s)
    # our sends reach his field on both forkers (none: stamped on our side; joint: the plan played as the attacker's)
    # and keep both forks past H until the field clears (T_clear) or he dies; only joint drives his side
    a_none, a_joint = out[att.label]
    h_none, h_joint = out["hold"]
    assert h_none.end_tick == h_joint.end_tick == t + 600
    for o in (a_none, a_joint):
        assert o.end_tick > t + 600 and (o.his.lives < h_none.his.lives or o.his.def_steps > h_none.his.def_steps)
    assert a_none.his.def_steps == h_none.his.def_steps  # no reactions of his in the none branch
    assert a_joint.his.def_steps > h_joint.his.def_steps  # sell_buy + income bought defence
    # the same batch on a 2-worker pool (recipes verified; plan_lives shipped as a forker attribute): equal records
    from bloonsim.decision.forkpool import ForkPool

    with ForkPool(gd, workers=2, verify_recipes=True) as pool:
        out2 = fork_all(_ctx(park, gd, budget_forks=3, executor=pool), [hold, att, farm], lambda c: brs, t + 600)
    assert out2 == out


@pytest.mark.needs_game_data
def test_rush_branch_is_answered_by_our_reaction_policy(gd, park):
    """The rush branch: our reaction policy (a default one armed with the monotone catalogue when the context has
    none) answers his rush inside the fork (a threat is a reserve); the fork reads without error and loses no more
    lives than the same rush unanswered. A new tower's chain (the generator's probe id, every action at offset 0) is
    stamped one tick after its placement (the native engine refuses an unknown id in a placement's tick)."""
    from bloonsim.decision.plan.forks import our_policy
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.decision.vulnfinder import VulnForker
    from bloonsim.match.actions import UpgradeTower

    me, t = 0, int(park.tick)
    pol, note = our_policy(_ctx(park, gd))
    assert pol is not None and pol.armed and "default ReactionPolicy" in note, note
    lat = lattice_for_state(park, 1 - me, gd, cash=float(park.players[1 - me].cash))
    plans = sorted(lat.plans(fractions=(1.0,)), key=lambda p: (float(p.cost), str(p.key)))
    if not plans:
        pytest.skip("no rush of his on the park position")
    rush = plans[-1]
    vf = VulnForker(park, me, gd, sim_s=20.0)
    vf.plan_lives = tuple(int(p.lives) for p in park.players)
    bare = vf.run_plan((), rush, (), t + 600, set_key="hold|rush0", me=me)
    ans = vf.run_plan((), rush, (), t + 600, set_key="hold|rush", me=me, policy=pol)
    assert not bare.error and not ans.error, (bare.error, ans.error)
    assert ans.ours.lives >= bare.ours.lives and ans.end_tick >= t + 600
    tack = _new_tower_action(park, gd, me)
    rows = vf._plan_ours(((t, tack), (t, UpgradeTower(99_999, 0)), (t + 5, UpgradeTower(99_999, 0))), me, t)
    assert rows == [(t, tack), (t + 1, UpgradeTower(99_999, 0)), (t + 5, UpgradeTower(99_999, 0))]


def _decide_park(park, gd, **kw):
    from bloonsim.decision.plan.planner import decide

    return decide(_ctx(park, gd, **kw))


@pytest.mark.needs_game_data
def test_decide_on_the_park_position(gd, park):
    """(ii) decide() in-process (executor None) with a tiny budget: a Decision with the hold among the evaluations,
    "plan:" lines, a chosen candidate, a first step whose actions verify against the token."""
    from bloonsim.decision.plan import invariants as INV
    from bloonsim.decision.plan.planner import Planner

    w0 = time.perf_counter()
    pl = Planner()
    d = pl.step(_ctx(park, gd, budget_forks=12))
    assert time.perf_counter() - w0 < 60
    assert d.hold is not None and any(e.candidate.label == "hold" for e in d.evaluations)
    assert d.lines and all(x.startswith("plan: ") for x in d.lines)
    assert any(x.startswith("plan: chose ") for x in d.lines)
    assert d.chosen is not None and d.forks >= 1 and d.horizon > int(park.tick)
    assert all(INV.verify(a, d.token) for a in d.first_step)
    # the next decision on the same position reuses the cached evaluations (no fork for them)
    d2 = pl.step(_ctx(park, gd, budget_forks=12))
    assert d2.cache_hits >= 1 and d2.forks <= d.forks


@pytest.mark.needs_game_data
def test_remembered_plan_shifts_the_later_steps_and_checks_legality(gd, park):
    """The previous decision's chosen candidate comes back as ``prev:<label>`` with its later steps shifted by the
    ticks elapsed; a step on a tower that is gone drops it."""
    from types import SimpleNamespace as NS

    from bloonsim.decision.plan.planner import remembered
    from bloonsim.decision.plan.types import Candidate
    from bloonsim.match.actions import UpgradeTower

    t = int(park.tick)
    dart = next(t_ for t_ in park.sides[0].towers.values() if t_.kind == "tower" and t_.type_name == "DartMonkey")
    tack = _new_tower_action(park, gd, 0)
    c = Candidate(label="new:TackTower+up", kind="new", actions=((0, tack), (96, UpgradeTower(int(dart.id), 0))),
                  cost=400.0)
    prev = NS(tick=t - 60, chosen=NS(candidate=c))
    r = remembered(_ctx(park, gd, previous=prev))
    assert r is not None and r.label == "prev:new:TackTower+up" and r.origin == "remembered"
    assert r.actions == ((36, UpgradeTower(int(dart.id), 0)),) and 0 < r.cost < 400.0
    gone = Candidate(label="up:gone", kind="tier", actions=((0, tack), (96, UpgradeTower(99_999, 0))), cost=1.0)
    assert remembered(_ctx(park, gd, previous=NS(tick=t - 60, chosen=NS(candidate=gone)))) is None


def test_a_wait_candidate_enacts_nothing_this_decision():
    """``wait:<move>`` buys after a payout the cash does not hold yet: its first step is empty (nothing emitted, no
    spend counted: decisions_b3_base t12192 logged ``wait:farm:place`` $1,100 on $1,070 as emitted); the plain
    candidate enacts its steps at offset <= enact_ticks."""
    from types import SimpleNamespace as NS

    from bloonsim.decision.plan.planner import enact_now
    from bloonsim.decision.plan.types import Candidate

    ctx = NS(enact_ticks=48)
    plain = Candidate(label="farm:place", kind="farm", actions=((0, "place"), (96, "up")), cost=1100.0)
    assert enact_now(plain, ctx) == ("place",)
    wait = Candidate(label="wait:farm:place", kind="farm", actions=((31, "place"),), cost=1100.0)
    assert enact_now(wait, ctx) == ()


@pytest.mark.needs_game_data
@requires("m19:t8704")
def test_decide_m19_t8704_upgrade_before_the_new_ace(gd):
    """(iii) m19:t8704 (r7 $484; the old bot sold Chipper #492 for a new Ace over up:Bloonc#534 0->10 + targeting):
    decide() with budget 64 and no kill plans completes under 60 s on the shared pool, never chooses the new Ace
    (invariant e), and logs its choice."""
    from bloonsim.decision.forkpool import shared_pool
    from bloonsim.decision.plan.planner import decide
    from bloonsim.decision.plan.types import PlanContext
    from tests.decision._live_positions import position

    pos = position("m19:t8704")
    st = pos.fork()
    me = int(pos.player)
    o = pos.obs()
    pl = st.players[me]
    ctx = PlanContext(state=st, obs=o, me=me, gd=pos.gd, tick=int(st.tick), round=int(o.round),
                      cash=float(pl.cash), free=float(pl.cash), income=float(pl.income),
                      executor=shared_pool(8, pos.gd), loadout=tuple(pl.loadout.towers),
                      his_loadout=tuple(st.players[1 - me].loadout.towers), map_name=str(st.sides[me].map_name),
                      side=str(st.sides[me].map_side), budget_forks=64)
    w0 = time.perf_counter()
    d = decide(ctx)
    wall = time.perf_counter() - w0
    print("\n".join(d.lines))
    print(f"m19:t8704 decide: {d.forks} forks, {wall:.1f} s wall")
    assert wall < 60
    assert d.chosen is not None and d.chosen.candidate.label != "new:MonkeyAce"
    assert any(x.startswith("plan: chose") for x in d.lines)


def _decide_small(name: str, budget: int = 16):
    from bloonsim.decision.forkpool import shared_pool
    from bloonsim.decision.plan.planner import decide
    from bloonsim.decision.plan.types import PlanContext
    from tests.decision._live_positions import position

    pos = position(name)
    st = pos.fork()
    me = int(pos.player)
    o = pos.obs()
    pl = st.players[me]
    pool = shared_pool(8, pos.gd)
    ctx = PlanContext(state=st, obs=o, me=me, gd=pos.gd, tick=int(st.tick), round=int(o.round),
                      cash=float(pl.cash), free=float(pl.cash), income=float(pl.income), executor=pool,
                      loadout=tuple(pl.loadout.towers), his_loadout=tuple(st.players[1 - me].loadout.towers),
                      map_name=str(st.sides[me].map_name), side=str(st.sides[me].map_side), budget_forks=budget)
    return pos, pool, decide(ctx)


@requires("m18:t7801", "m19:t8704")
def test_shared_pool_forks_a_second_trace_with_other_rules(gd):
    """m18 (Arena / FreePowerups_BoostsOnly) then m19 (Arena / Default) in one process: same data files, same
    GameData fingerprint, other rules. The shared pool used to keep m18's GameData and every m19 fork failed
    natively ("config mode/ruleset differs from GameData"); it now keys on forkpool.data_identity (files + mode +
    ruleset) and replaces the pool, and both positions fork with no error."""
    from bloonsim.decision.forkpool import data_identity

    p18, pool18, d18 = _decide_small("m18:t7801")
    p19, pool19, d19 = _decide_small("m19:t8704")
    assert data_identity(p18.gd)[0] == data_identity(p19.gd)[0]  # the case: one fingerprint, two rule sets
    assert data_identity(p18.gd) != data_identity(p19.gd)
    assert data_identity(pool19.gd) == data_identity(p19.gd)
    for d in (d18, d19):
        assert d.forks > 0
        assert not [x for x in d.lines if "fork error" in x], d.lines


@pytest.mark.needs_game_data
def test_an_errored_hold_is_unread_not_dead(gd, park, monkeypatch):
    """Live arena_20261106T040549Z t1743: every hold fork errored, the hold read V 0 / worst 0 "hold fails" as a
    death. Now the hold is forked once more, then read from the survival scan's forecast (``scan_forecast``),
    flagged unknown and never ranked; an errored candidate is dropped, not scored."""
    from bloonsim.decision.plan import forks as FK
    from bloonsim.decision.plan.planner import decide

    real = FK.fork_all
    calls: list[tuple[str, ...]] = []

    def broken(ctx, cands, branches_of, H, *, info=None):
        out = real(ctx, cands, branches_of, H, info=info)
        calls.append(tuple(c.label for c in cands))
        if [c.label for c in cands] == ["hold"]:
            out["hold"] = [replace(o, error="error: planted") for o in out["hold"]]
        return out

    monkeypatch.setattr(FK, "fork_all", broken)
    lives = int(park.players[0].lives)
    d = decide(_ctx(park, gd, budget_forks=8, scan_forecast=(43, lives, False)))
    assert calls[:2] == [("hold",), ("hold",)]  # one retry
    assert d.hold is not None and d.hold.unknown and d.hold.lives_lost_worst == 43 and not d.hold.dead_branches
    assert all(e.candidate.label != "hold" for e in d.evaluations)
    assert any(x.startswith("plan: hold unread") and "loses 43" in x for x in d.lines), d.lines
    # without a forecast the hold stays unread (no death bound) and is still not ranked
    calls.clear()
    d2 = decide(_ctx(park, gd, budget_forks=8))
    assert d2.hold.unknown and all(e.candidate.label != "hold" for e in d2.evaluations)
    assert any(x == "plan: hold unread (every hold fork errored), no scan forecast" for x in d2.lines)


@pytest.mark.needs_game_data
def test_pool_shared_by_two_threads_keeps_every_record(gd, park):
    """Live arena_20261106T040549Z t1681 / t1743: the planner forked on the decider thread while the think thread's
    speculation forked on the same pool ("waiting for a fork that is neither queued nor running", a '_Fork' record
    read as a plan record). Two threads fork the plan recipe (hold + a cycle row) on one 2-worker pool: no error,
    and the records equal the in-process ones."""
    import threading

    from bloonsim.decision.forkpool import ForkPool
    from bloonsim.decision.plan.forks import fork_all
    from bloonsim.decision.plan.types import Branch, Candidate

    t = int(park.tick)
    hold = Candidate(label="hold", kind="hold", actions=(), cost=0.0)
    cyc = Candidate(label="cycle:x", kind="cycle", actions=(), cost=0.0)
    brs = [Branch("none", 0.5), Branch("joint", 0.5, reaction_set=("sell_buy", "income"), delay=60)]
    ref = fork_all(_ctx(park, gd, budget_forks=8), [hold, cyc], lambda c: brs, t + 300)
    errs: list[str] = []
    with ForkPool(gd, workers=2) as pool:
        def run(n: int) -> None:
            for _ in range(n):
                try:
                    out = fork_all(_ctx(park, gd, budget_forks=8, executor=pool), [hold, cyc], lambda c: brs, t + 300)
                except Exception as e:  # noqa: BLE001
                    errs.append(f"{type(e).__name__}: {e}")
                    continue
                errs.extend(o.error for rows in out.values() for o in rows if o.error)
                if out != ref:
                    errs.append("records differ")
        th = threading.Thread(target=run, args=(4,))
        th.start()
        run(4)
        th.join(timeout=50)
    assert not errs, errs
