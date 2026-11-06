"""The v2 planner core (``bloonsim/decision/plan/forks.py`` / ``planner.py``): the ``"plan"`` fork recipe (``VulnForker.run_plan``, forkpool job kind ``"plan"``) on a synthetic Park position,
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


def _our_plan(park, gd, me=0):
    from bloonsim.decision.rushes import lattice_for_state

    lat = lattice_for_state(park, me, gd, cash=float(park.players[me].cash) + 300.0)
    plans = sorted(lat.plans(), key=lambda p: (float(p.cost), str(p.key)))
    return plans[0] if plans else None


