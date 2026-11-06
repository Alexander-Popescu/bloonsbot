"""The send executor and the decision record after the overhaul v2 swap (``decision/actions.py`` keeps the kill
order's ``SendPlanAction`` / ``KillOrder``, the ``Actuation`` handle and the opponent scripts' actions; the rung
arbiter was deleted): the ``SendPlanAction`` schedule against the kill finder's, the order's burst through the
player's executor (stamped with a plan token), and the headless match of ``search:default,defence=0`` vs ``meta`` to
round 6 digest-pinned (``fixtures/actions_digests.json``, re-pinned for the v2 planner)."""

from __future__ import annotations

import hashlib
import json
import pathlib
from dataclasses import replace

import pytest

from bloonsim.decision.actions import GateRef, KillOrder, SendPlanAction
from bloonsim.decision.config import preset
from bloonsim.match.config import Loadout, MatchConfig

FIXTURES = pathlib.Path(__file__).with_name("fixtures")
META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")


def _setup(gd, rnd, cash, *, spec="default", cls=None):
    """A planted board: a scenario state at a fixed round, the player reset on it (no match bound: no planning)."""
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1)
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=300.0, lives=150),
                           PlayerSpec(cash=500.0, income=300.0, lives=150)), natural_waves="none")
    ms = build_state(sc, gd)
    p = (cls or SearchPlayer)(preset(spec), gd=gd)
    p.reset(match_info(ms, gd, 0))
    p.model = None
    obs = build_observation(ms, gd, 0, ms.config.visibility[0], ms.tick)
    return p, ms, obs


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


# ------------------------------------------------------------------------------------------------------------------
# the kill order: the SendPlanAction's schedule is the kill finder's
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_send_plan_schedule_equals_the_kill_finders(gd):
    """``SendPlanAction.from_plan(plan, plan.tick0)``: the not-before ticks of its sends are ``plan.purchase_ticks``
    for every spaced plan of the lattice, its boost index the plan's; an all-out plan has no offsets. The order it
    wraps is the ``KillOrder`` the player keeps (``_order_from_plan``)."""
    from bloonsim.decision.rushes import lattice_for_state

    p, ms, obs = _setup(gd, 13, 3000.0)
    lat = lattice_for_state(ms, 0, gd, cash=3000.0, income=300.0, spacing_options=p.scfg.kill_finder_spacings,
                            horizon_s=p.scfg.kill_horizon_s, max_pairs=p.scfg.kill_finder_pairs)
    plans = lat.plans(64)
    spaced = [q for q in plans if q.spacing != "allout" and len(q.purchase_ticks) > 1]
    allout = [q for q in plans if q.spacing == "allout"]
    assert spaced and allout
    n = 0
    for q in spaced:
        a = SendPlanAction.from_plan(q, q.tick0, 900)
        assert a.purchase_ticks() == q.purchase_ticks, (q.key, a.purchase_ticks(), q.purchase_ticks)
        assert a.boost_at == (q.boost_index() or 0) and a.boost == (q.boost_index() is not None)
        assert [s for s in a.sends] == [(s.bloonset, s.camo, s.regrow) for s in q.sends]
        assert a.order.expires == q.tick0 + (q.purchase_ticks[-1] - q.purchase_ticks[0]) + 900
        n += 1
    assert n >= 3
    q = allout[0]
    a = SendPlanAction.from_plan(q, q.tick0 + 30, 900, gate=GateRef("kill", "kill@t1", "robust"), source="kill")
    assert a.offsets == () and a.purchase_ticks() == () and a.key == f"send:{q.key}" and a.gate.kind == "kill"
    k = p._order_from_plan(q, obs.tick, gate=a.gate, obs=obs)
    assert isinstance(k, KillOrder) and k.action is SendPlanAction.of(k) and k.gate == a.gate
    assert [r for r in p.option_log if r["kind"] == "send_plan"][-1]["event"] == "start"


@pytest.mark.needs_game_data
def test_the_planners_kill_order_goes_out_at_the_schedule_stamped(gd):
    """A spaced plan's order (as ``_plan_enact`` makes it for an attack candidate) on a planted board, decided every
    tick: each send goes out on the first decision at or after its not-before tick, never before, every one with a
    plan token (the live enactor guard), and the option log closes it ``issued``."""
    from bloonsim.decision.plan import invariants as INV
    from bloonsim.decision.rushes import lattice_for_state

    p, ms, obs = _setup(gd, 13, 5000.0)
    p.cfg = replace(p.cfg, build=(), eco_reserve=1e9, sends_per_decision=0, queue_limit=4)
    lat = lattice_for_state(ms, 0, gd, cash=2000.0, income=300.0, spacing_options="spaced:2,delay:6",
                            horizon_s=p.scfg.kill_horizon_s, max_pairs=0)
    q = next(x for x in lat.plans(128) if x.spacing != "allout" and 2 <= len(x.purchase_ticks) <= 4
             and x.boost == "none")
    k = p._order_from_plan(q, obs.tick, gate=GateRef("plan", f"plan@t{obs.tick}", "V"), obs=obs)
    p._kill = k
    sched = SendPlanAction.of(k).purchase_ticks()
    sent: list[int] = []
    t = int(obs.tick)
    while p._kill is not None and t < obs.tick + 2000:
        o = replace(obs, tick=t)
        out = p._spend(o, [], [])
        for x in out:
            if x.kind == "send":
                sent.append(t)
                assert INV.token_of(x.action) is not None, x
        for x in out:  # the runner would hand them to the match; the queue model needs them pending
            p._pending.append(x)
        t += 1
    assert len(sent) == len(sched), (sent, sched)
    assert all(s >= nb for s, nb in zip(sent, sched)), (sent, sched)
    assert sent[0] == sched[0]
    rows = [r for r in p.option_log if r["kind"] == "send_plan"]
    assert [r["event"] for r in rows] == ["start", "end"] and rows[1]["outcome"].startswith("issued")
    assert p.kill_gate_stats.get("issued_all") == 1


# ------------------------------------------------------------------------------------------------------------------
# the headless match, digest-pinned
# ------------------------------------------------------------------------------------------------------------------

def _play_fixture_match(gd, row):
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    ps = [make_player(row["p0"], gd), make_player(row["p1"], gd)]
    cfg = MatchConfig(map_name="park", seed=row["seed"], core="cpp_full",
                      loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
    m = Match.new(cfg, gd)
    ps[0].bind_match(m, 0)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
    start_players(m, slots)
    while m.result is None and m.state.round.current < row["until_round"]:
        drive(m, slots, 600)
    return m, ps


def _fixture_rows():
    return json.loads((FIXTURES / "actions_digests.json").read_text())


@pytest.mark.needs_game_data
def test_headless_match_digest_short(gd):
    """``search:default,defence=0`` vs ``meta`` to round 6: digest, tick, issued kinds and the kill gate's counts
    equal to the pinned row (the orders carry the planner's wall times: not hashed); no error line; every decision
    record is the planner's (arbiter ``plan_v2``, a ``plan`` summary on the planning decisions)."""
    row = next(r for r in _fixture_rows() if r["p0"] == "search:default,defence=0")
    m, ps = _play_fixture_match(gd, row)
    assert m.digest() == row["digest"], (row["p0"], row["p1"], int(m.tick))
    assert int(m.tick) == row["tick"]
    for p, want in zip(ps, row["players"]):
        assert dict(p.stats["by_kind"]) == want["by_kind"], p.name
    p = ps[0]
    want = row["players"][0]
    assert _sha(list(p.spend_trace)) == want["spend_trace_sha"]
    assert {k: v for k, v in p.kill_gate_stats.items() if k in want["kill_gate_stats"]} == want["kill_gate_stats"]
    assert not [o for o in p.orders if "error" in o]
    assert p.spend_records
    for rec in p.spend_records:
        assert {"tick", "round", "cash", "candidates", "choices", "holds", "arbiter", "plan"} <= set(rec)
        assert rec["arbiter"] == "plan_v2" and rec["holds"] == []
        for cand in rec["candidates"]:
            assert {"kind", "key", "cost", "V", "worst_lives"} <= set(cand)
        for ch in rec["choices"]:
            assert {"kind", "key", "cost", "actions"} <= set(ch) and ch["actions"]
    planned = [r for r in p.spend_records if r["plan"] is not None]
    assert planned and all({"chosen", "V", "V_hold", "horizon", "forks", "wall_ms", "cache_hits", "refusals"}
                           <= set(r["plan"]) for r in planned)
