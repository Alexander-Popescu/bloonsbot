"""Lattice coverage (docs/decision/DESIGN.md "Lattice coverage", branch ``dec-powers``; DIAG_BR_2026-10-19 fix 8).

The vulnerability finder's 12-plan lattice is scaled to the opponent's cash, so the cheap boosted single MOAB / BFB
that killed games 4 and 18 of the diagnosis was never judged. ``opponent_plans(minimal=True)`` (the live player)
always adds one send of each MOAB-class bloon (MOAB, BFB, ZOMG: the cheapest plain unlocked variant), with and
without Bloon Boost, from the round it unlocks, when the cash estimate (plus the payouts in the horizon) pays it,
whatever ``max_plans`` cuts. Board: the round-10 Park board of ``test_vulnfinder`` with the attacker's round
counter moved (the send catalogue reads it)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.needs_game_data

ME = 1


def _state(gd, rnd, boost_uses_left=None):
    import test_vulnfinder as tv
    from bloonsim.match.snapshot import clone_state

    ms = clone_state(tv.board(gd, "base"), drop_events=True)
    ms.sides[1 - ME].round.round = int(rnd)
    if boost_uses_left is not None:
        for t in ms.players[1 - ME].powers:
            if t.power == "BloonPower_Boost":
                t.uses = t.max_uses - boost_uses_left
                t.elapsed = 1e6  # off cooldown
    return ms


def _keys(plans):
    return [p.key for p in plans]


def test_minimal_moab_class_plans(gd):
    from bloonsim.decision.vulnfinder import opponent_plans

    kw = dict(max_plans=3, horizon_s=0.5)
    ms = _state(gd, 22, boost_uses_left=1)
    rich = opponent_plans(ms, ME, gd, cash=10000.0, minimal=True, **kw)
    keys = _keys(rich)
    # cheapest plain variant; on a price tie the Group one (spawns ~1 s after the purchase, inside the boost)
    for b in ("MOABGroup1", "BFBGroup1", "ZOMGSpaced1"):
        assert f"1x{b}|allout" in keys and f"1x{b}|allout|boost:first" in keys, keys
    assert not any(k.startswith(("1xMOABSpaced1|", "1xBFBSpaced1|")) for k in keys[1:7]), keys
    plain = opponent_plans(ms, ME, gd, cash=10000.0, **kw)
    assert len(plain) == 3 and _keys(plain) == [k for k in keys if k in _keys(plain)]  # the lattice kept, in order
    assert len(keys) <= 3 + 6 and len(set(keys)) == len(keys)
    assert keys[0] == plain[0].key  # the extras after the lattice's first third (max_plans 3: after one plan)
    # affordability: $2000 pays a MOAB, not a BFB nor a ZOMG
    mid = _keys(opponent_plans(ms, ME, gd, cash=2000.0, minimal=True, **kw))
    assert "1xMOABGroup1|allout" in mid and not any("BFB" in k or "ZOMG" in k for k in mid if k.startswith("1x")), mid
    # unlock rounds: no ZOMG before round 22, no MOAB-class at all before round 18; MOABSpaced1 before MOABGroup1
    r20 = _keys(opponent_plans(_state(gd, 20, boost_uses_left=1), ME, gd, cash=10000.0, minimal=True, **kw))
    assert "1xBFBSpaced1|allout" in r20 and not any(k.startswith("1xZOMG") for k in r20), r20
    r18 = _keys(opponent_plans(_state(gd, 18, boost_uses_left=1), ME, gd, cash=10000.0, minimal=True, **kw))
    assert "1xMOABSpaced1|allout" in r18 and not any(k.startswith("1xBFB") for k in r18), r18
    r17 = _keys(opponent_plans(_state(gd, 17, boost_uses_left=1), ME, gd, cash=10000.0, minimal=True, **kw))
    assert not any(k.startswith(("1xMOAB", "1xBFB", "1xZOMG")) for k in r17), r17
    # no Bloon Boost left: the unboosted ones only
    nob = _keys(opponent_plans(_state(gd, 22, boost_uses_left=0), ME, gd, cash=10000.0, minimal=True, **kw))
    assert "1xMOABGroup1|allout" in nob and not any("boost" in k for k in nob), nob
