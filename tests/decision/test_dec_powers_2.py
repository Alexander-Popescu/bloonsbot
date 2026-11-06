"""The survival scan's power reserve and the eco policy's Eco Boost, from the pro table
(``bloonsim/decision/power_use.json``, ``python -m bloonsim.decision.power_use build``: 285 pro matches).

The E10 match-4 dry-chain replay with ``scan.powers`` and no reserve spent all three Monkey Glue uses in rounds
1-3 (t1461, t2223, t3009) and never fired its Eco Boost. The positions are the match-4 trace's own states (the
importer's fork base); the round-18 rush is planted (10 x ZebraSpaced1 queued onto our side at t18686, the tick of
the real match's second Glue).
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from tests.decision.test_dec_powers import M4_TRACE, _need_trace, _planted, _pro_driver

pytestmark = pytest.mark.needs_game_data

#: the scan searches' fork points of the replay's three Glue uses (rounds 1, 2, 3) and the real match's second Glue
T_R1, T_R2, T_R3, T_R18 = 1401, 2163, 2949, 18686
GLUE = "TrackPower_MonkeyGlue"
_CACHE: dict = {}


def _states():
    if "states" not in _CACHE:
        from bloonsim.live.importer import Importer, LiveContext, snapshots_of
        from bloonsim.live.state import fork_base
        from bloonsim.trace import dataset as DS

        tc = DS.open_context(str(M4_TRACE))
        imp = Importer(LiveContext.from_trace_context(tc))
        want, out = sorted({T_R1, T_R2, T_R3, T_R18}), {}
        for s in snapshots_of(tc.trace.frames()):
            imp.update(s)
            if s.tick >= want[0]:
                out[want.pop(0)] = fork_base(imp)
                if not want:
                    break
        _CACHE["states"] = (out, imp.gd)
    return _CACHE["states"]


def _driver(tick, rush=None):
    """The pro live player (reserve on) on the match-4 state at ``tick`` (a planted rush queued onto our side)."""
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state

    states, gd = _states()
    m = Match.from_state(clone_state(states[tick], drop_events=True), gd)
    if rush is not None:
        m.state.players[1].cash = 1e6
        m.submit(1, [SendBloons(rush[0])] * rush[1])
        m.step(2)
    d = _pro_driver(gd, m)
    d.p.behaviour = d.p.behaviour.with_params({"scan.power_reserve": True})
    return d, m, gd


def _with_uses(obs, power, uses_left):
    views = tuple(replace(v, uses_left=uses_left) if v.power == power else v for v in obs.me.powers)
    return replace(obs, me=replace(obs.me, powers=views))


# ------------------------------------------------------------------------------------------------------------------
# the table and its rules
# ------------------------------------------------------------------------------------------------------------------
def test_power_use_table_rules():
    """The measured table's rules: Monkey Glue (no pro holds it) speaks through the Track pool (uses 1 / 2 / 3 from
    rounds 1 / 3 / 4, the pros' p10; the last kept to round 8, their median); Red Hot Spikes has its own row (440
    uses); the purchase threshold is the pros' cash on hand at a rush-answering power use (p75 by round bucket); the
    Eco Boost rounds are the pros' p50 per use (4 / 7 / 10); 37% of pro rushes were answered with a power."""
    from bloonsim.decision import power_use as PU

    t = PU.table()
    assert t["meta"]["matches"] == 285 and "TrackPower_MonkeyGlue" not in t["defensive"]["powers"]
    assert [PU.schedule_round(GLUE, "Track", n) for n in (1, 2, 3)] == [1, 3, 4]
    assert PU.reserve_round(GLUE, "Track") == 8
    assert PU.reserve_round("TrackPower_RedHotSpikes", "Track") == 7
    assert PU.reserve_round("TowerPower_Boost", "Tower") == 16
    assert [PU.purchase_threshold(r) for r in (2, 8, 12, 18, 25)] == [688.75, 901.175, 1596.95, 2188.7, 14218.8]
    assert PU.purchase_threshold(2, "p50") == 467.25
    assert [PU.eco_boost_round(n) for n in (1, 2, 3)] == [4, 7, 10]
    r = t["rushes"]
    assert r["answered_with_power"] == pytest.approx(0.3707)
    assert r["by_family"]["Rainbow"]["answered"] == pytest.approx(0.6726)
    assert r["by_family"]["Lead"]["answered"] == pytest.approx(0.5233)


# ------------------------------------------------------------------------------------------------------------------
# Eco Boost
# ------------------------------------------------------------------------------------------------------------------
def _eco_obs(obs, rnd, uses_left=3, ready_in=0.0):
    from bloonsim.match.observation import PowerView

    views = tuple(v for v in obs.me.powers if not v.power.startswith("EconomyPower")) + (
        PowerView("EconomyPower_EcoBoost", uses_left, ready_in),)
    return replace(obs, round=rnd, me=replace(obs.me, powers=views))
